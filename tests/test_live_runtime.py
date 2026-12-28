"""Haejo Live runtime: transport, card lifecycle and single guarded dispatch.

Every test uses an independent fake driver; classifier and selector are fakes
or the real deterministic Korean modules. Nothing here touches a real app,
helper, screen or microphone.
"""
import io
import json
import os
import tempfile
import threading
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from haejo import live_runtime as lr

try:
    from tests.fixtures.live_log_check import receipt_payload
except ImportError:
    from fixtures.live_log_check import receipt_payload

EPOCH = 'a' * 32
ENV = {'HAEJO_LIVE_EPOCH': EPOCH, 'HAEJO_HELPER_FD': '3'}
SAFARI = 'com.apple.Safari'
ARGS = lr.LiveArgs(SAFARI, 4242, 77, EPOCH)
SECRET_TEXT = '비밀메모 금액 칠천원 secret-utterance'


@dataclass(frozen=True)
class Intent:
    kind: str
    query: str = ''
    row: int | None = None
    amount: int | None = None
    corrected: bool = False
    reason: str = ''
    flow_name: str = ''
    relative: bool = False
    submit_forbidden: bool = False


@dataclass(frozen=True)
class Cand:
    index: int
    role: str
    identifier: str
    label: str
    frame: tuple
    binding: str
    value: str
    row: int | None
    amount: int | None
    enabled: bool


def binding(n):
    return format(n, '064x')


def item(index, role, label, identifier, value='', bind=None, enabled=True, y=None):
    return {'index': index, 'role': role, 'label': label, 'identifier': identifier,
            'frame': [10, 20 + index * 40 if y is None else y, 100, 22], 'focused': False, 'enabled': enabled,
            'binding': binding(index + 1) if bind is None else bind, 'value': value}


def expense_items(amount='1200'):
    return [item(1, 'AXTextField', '교통비 금액', 'haejo-live-trip-amount', amount),
            item(2, 'AXButton', '제출', 'haejo-live-trip-submit'),
            item(3, 'AXStaticText', '메모', '', bind='')]


class FakeDriver:
    def __init__(self, items=None, *, complete=True, live=True, act_reply=None, act_raises=False,
                 release_reply=None):
        self.items = expense_items() if items is None else items
        self.complete, self.live = complete, live
        self.act_reply = act_reply or {'type': 'acted'}
        self.act_raises = act_raises
        self.release_reply = release_reply or {'type': 'targets_released', 'observation_invalidated': True}
        self.calls = []
        self.after_act = None
        self.on_observe = None

    def observe(self, target, **kwargs):
        self.calls.append(('observe', target, kwargs))
        if self.on_observe:
            self.on_observe(self)
        reply = {'type': 'observation', 'obs_id': f'o{len(self.observes())}', 'tree': 'x'}
        if self.live:
            reply['live'] = {'epoch': EPOCH, 'pid': 4242, 'window_id': 77, 'window_frame': [0, 0, 800, 600],
                             'complete': self.complete, 'items': json.loads(json.dumps(self.items))}
        return reply

    def act(self, obs_id, target, action, **kwargs):
        self.calls.append(('act', obs_id, target, action, kwargs))
        if self.act_raises:
            raise RuntimeError('peer text ' + SECRET_TEXT)
        if self.after_act:
            self.after_act(self, action)
        return self.act_reply

    def scope_window(self, target, window_id):
        self.calls.append(('scope_window', target, window_id))
        return {'type': 'window_scope', 'window_id': window_id}

    def release_targets(self):
        self.calls.append(('release_targets',))
        return self.release_reply

    def acts(self):
        return [c for c in self.calls if c[0] == 'act']

    def observes(self):
        return [c for c in self.calls if c[0] == 'observe']

    def names(self):
        return [c[0] for c in self.calls]


def classify_by(mapping):
    def classify(text, *, final=True):
        return mapping.get((text, final), mapping.get(text, Intent('hold')))
    return classify


def select_by_identifier(snapshot, intent, *, anchor=None, pointer=None):
    """Fake selector: exact identifier in ``query``; submit carries its pair's amount."""
    for it in snapshot['items']:
        if it['identifier'] and it['identifier'] == intent.query:
            amount = int(it['value']) if it['value'].isdigit() else None
            if it['identifier'].endswith('-submit'):
                pair = it['identifier'][:-len('-submit')] + '-amount'
                amount = next((int(o['value']) for o in snapshot['items']
                               if o['identifier'] == pair and o['value'].isdigit()), None)
            return Cand(it['index'], it['role'], it['identifier'], it['label'], tuple(it['frame']),
                        it['binding'], it['value'], 1, amount, it['enabled'])
    return None


class Pipes:
    """Menu side of the private pipes."""
    def __init__(self):
        self.in_r, self.in_w = os.pipe()
        self.out_r, self.out_w = os.pipe()

    def write(self, *messages, close=True):
        for m in messages:
            line = m if isinstance(m, bytes) else json.dumps(m, ensure_ascii=False).encode()
            os.write(self.in_w, line + b'\n')
        if close:
            self.close_input()

    def close_input(self):
        if self.in_w is not None:
            os.close(self.in_w); self.in_w = None

    def replies(self):
        if self.out_w is not None:
            os.close(self.out_w); self.out_w = None
        data = b''
        while True:
            chunk = os.read(self.out_r, 65536)
            if not chunk:
                break
            data += chunk
        return [json.loads(line) for line in data.decode().splitlines()]

    def close(self):
        for fd in (self.in_r, self.in_w, self.out_r, self.out_w):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def req(kind, value):
    key = 'token' if kind == 'confirm' else 'text'
    return {'epoch': EPOCH, 'type': kind, key: value}


AMOUNT = {SECRET_TEXT: Intent('set_amount', query='haejo-live-trip-amount', amount=5000)}
SUBMIT = {SECRET_TEXT: Intent('submit', query='haejo-live-trip-submit')}


class SessionHarness(unittest.TestCase):
    args = ARGS

    def setUp(self):
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.flows = os.path.join(tmp.name, 'absent-flows')   # never the user's library

    def session(self, driver, mapping=None, *, classify=None, select=select_by_identifier, **kw):
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        kw.setdefault('flow_directory', self.flows)
        return lr.LiveSession(self.args, driver, channel, classify=classify or classify_by(mapping or {}),
                              select=select, **kw)

    def offer(self, driver, mapping, text=SECRET_TEXT, **kw):
        """Final → card, menu input left open. Returns (session, card reply)."""
        self.pipes.write(req('final', text), close=False)
        s = self.session(driver, mapping, **kw)
        self.assertFalse(s._handle(s.channel.receive(s.deadline, clock=s.clock)))
        card = self.pipes.replies()[-1]
        self.assertEqual(card['state'], 'confirm', card)
        self.pipes.out_r, s.channel.write_fd = os.pipe()     # fresh reply pipe for the rest
        self.pipes.out_w = s.channel.write_fd
        return s, card

    def confirm(self, s, token):
        done = s._handle(req('confirm', token))
        return done, self.pipes.replies()


class ArgumentTests(unittest.TestCase):
    def test_launcher_argv_and_environment_epoch(self):
        args, problem = lr.parse_args(['com.example.App', '12', '34'], ENV)
        self.assertIsNone(problem)
        self.assertEqual(args, lr.LiveArgs('com.example.App', 12, 34, EPOCH))

    def test_refusals(self):
        bad = [
            ['com.example.App', '12', '34', EPOCH],          # epoch never on argv
            ['com.example.App', '12', '34', '--helper'],
            ['com.example.App', '12'],
            ['com.example.App', '012', '34'],
            ['com.example.App', '12', '0'],
            ['com.example.App', '-1', '34'],
            ['app', '12', '34'],
            ['com.example/App', '12', '34'],
            ['com.example.앱', '12', '34'],
            ['com.example.App', '１２', '34'],
            ['com.example.App', '12', '99999999999'],
        ]
        for argv in bad:
            with self.subTest(argv=argv):
                self.assertEqual(lr.parse_args(argv, ENV), (None, 'invalid_arguments'))

    def test_requires_authenticated_launcher_environment(self):
        argv = ['com.example.App', '12', '34']
        for env in ({'HAEJO_HELPER_FD': '3'}, {'HAEJO_LIVE_EPOCH': 'B' * 32, 'HAEJO_HELPER_FD': '3'},
                    {'HAEJO_LIVE_EPOCH': 'b' * 31, 'HAEJO_HELPER_FD': '3'}, {'HAEJO_LIVE_EPOCH': EPOCH}):
            with self.subTest(env=sorted(env)):
                self.assertEqual(lr.parse_args(argv, env)[1], 'live_launcher_required')


class ChannelTests(SessionHarness):
    def receive_error(self, raw, limit=None):
        os.write(self.pipes.in_w, raw)
        self.pipes.close_input()
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        with self.assertRaises(lr.ChannelInvalid) as caught, \
                mock.patch.object(lr, 'MAX_LINE_BYTES', limit or lr.MAX_LINE_BYTES):
            channel.receive(lr.time.monotonic() + 2)
        return caught.exception.reason

    def test_unknown_field_and_type(self):
        e = EPOCH.encode()
        self.assertEqual(self.receive_error(b'{"epoch":"' + e + b'","type":"final","text":"x","extra":1}\n'),
                         'request_unsupported')
        self.setUp()
        self.assertEqual(self.receive_error(json.dumps({'epoch': EPOCH, 'type': 'confirm', 'text': 'yes'}).encode() + b'\n'),
                         'request_unsupported')

    def test_epoch_mismatch(self):
        self.assertEqual(self.receive_error(json.dumps(req('final', 'x') | {'epoch': 'b' * 32}).encode() + b'\n'),
                         'epoch_mismatch')

    def test_oversize(self):
        self.assertEqual(self.receive_error(b'{' + b' ' * 100 + b'}\n', limit=64), 'request_too_large')

    def test_malformed_nonfinite_duplicate_and_surrogate(self):
        e = EPOCH.encode()
        for raw in (b'not json\n', b'[1]\n', b'\xff\xfe\n',
                    b'{"epoch":"' + e + b'","type":"final","text":NaN}\n',
                    b'{"epoch":"' + e + b'","type":"final","text":"a","text":"b"}\n',
                    b'{"epoch":"' + e + b'","type":"final","type":"confirm","text":"a"}\n',
                    b'{"epoch":"' + e + b'","type":"final","text":"\\ud800"}\n',
                    json.dumps(req('confirm', 'Z' * 32)).encode() + b'\n'):
            with self.subTest(raw=raw[:60]):
                self.setUp()
                self.assertEqual(self.receive_error(raw), 'request_malformed')

    def test_truncated_frame_at_eof(self):
        self.assertEqual(self.receive_error(b'{"epoch":'), 'request_truncated')

    def test_reply_drops_unknown_fields_token_outside_confirm_and_bad_labels(self):
        reply = lr.make_reply(EPOCH, 'held', 'x_y', text='spoken', token='a' * 32, amount=-1, label='L',
                              window_frame=[0, 0, float('nan'), 1])
        self.assertEqual(reply, {'epoch': EPOCH, 'state': 'held', 'reason': 'x_y', 'label': 'L'})
        self.assertEqual(lr.make_reply(EPOCH, 'bogus', 'Free Text')['reason'], 'internal_error')
        self.assertNotIn('label', lr.make_reply(EPOCH, 'held', 'x', label='a\ud800'))
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        self.assertTrue(channel.send('preview', 'x', label='\udcff', target_frame=(1, 2, 3, 4)))
        self.assertEqual(self.pipes.replies(), [{'epoch': EPOCH, 'state': 'preview', 'reason': 'x',
                                                 'target_frame': [1.0, 2.0, 3.0, 4.0]}])


def frame(text, **dumps):
    """The request line exactly as a JSON encoder would write it (newline included)."""
    return json.dumps(req('final', text), **dumps).encode() + b'\n'


class FrameBoundTests(unittest.TestCase):
    """Menu/launcher bounds: 16 KiB per line with its newline, 4096 UTF-8 bytes of text.

    Large inputs go through a writer thread (or a regular file) so a pipe that
    fills up can never block the test; Python must refuse without reading on.
    """

    def receive(self, data, *, via='thread'):
        if via == 'file':
            handle = tempfile.TemporaryFile()
            self.addCleanup(handle.close)
            handle.write(data); handle.seek(0)
            read_fd, done = handle.fileno(), None
        else:
            read_fd, write_fd = os.pipe()
            def feed():
                try:
                    view = memoryview(data)
                    while view:
                        view = view[os.write(write_fd, view):]
                except OSError:
                    pass                         # reader refused and closed: expected
                finally:
                    os.close(write_fd)
            done = threading.Thread(target=feed, daemon=True)
            done.start()
        out_r, out_w = os.pipe()
        try:
            channel = lr.LiveChannel(read_fd, out_w, EPOCH)
            try:
                return channel.receive(lr.time.monotonic() + 5)
            except lr.ChannelInvalid as exc:
                return exc.reason
        finally:
            for fd in (out_r, out_w) + ((read_fd,) if via != 'file' else ()):
                os.close(fd)
            if done is not None:
                done.join(5)
                self.assertFalse(done.is_alive(), 'writer blocked')

    def assertAccepted(self, text, **dumps):
        data = frame(text, **dumps)
        self.assertLessEqual(len(data), lr.MAX_LINE_BYTES)
        message = self.receive(data)
        self.assertIsInstance(message, dict, message)
        self.assertEqual(message['text'], text)

    def test_limits_match_the_menu_and_launcher(self):
        self.assertEqual((lr.MAX_LINE_BYTES, lr.MAX_TEXT_BYTES), (16384, 4096))

    def test_text_at_the_byte_bound_is_accepted(self):
        cases = {'ascii': 'a' * 4096, 'quotes': '"' * 4096, 'backslashes': '\\' * 4096,
                 'newlines': '\n' * 4096, 'korean': '가' * 1365 + 'a', 'emoji': '\U0001F600' * 1024,
                 'mixed': ('가"\\' * 1000)[:1360]}
        for name, text in cases.items():
            self.assertLessEqual(len(text.encode()), 4096, name)
            for ascii_only in (False, True):
                with self.subTest(name=name, ensure_ascii=ascii_only):
                    self.assertAccepted(text, ensure_ascii=ascii_only)

    def test_text_over_the_byte_bound_is_refused(self):
        for name, text in {'ascii': 'a' * 4097, 'korean': '가' * 1366, 'emoji': '\U0001F600' * 1025,
                           'quotes': '"' * 4097}.items():
            with self.subTest(name=name):
                self.assertEqual(self.receive(frame(text, ensure_ascii=False)), 'request_too_large')

    def test_invalid_unicode_is_malformed_not_crashing(self):
        e = EPOCH
        for escaped in ('\\ud800', '\\udfff', 'a\\ud83d', '\\ude00\\ud83d'):
            with self.subTest(escaped=escaped):
                raw = ('{"epoch":"%s","type":"final","text":"%s"}\n' % (e, escaped)).encode()
                self.assertEqual(self.receive(raw), 'request_malformed')
        pair = ('{"epoch":"%s","type":"final","text":"\\ud83d\\ude00"}\n' % e).encode()
        self.assertEqual(self.receive(pair)['text'], '\U0001F600')
        self.assertEqual(self.receive(b'{"epoch":"' + e.encode() + b'","type":"final","text":"\xed\xa0\x80"}\n'),
                         'request_malformed')

    def test_line_bound_includes_the_newline(self):
        base = frame('x')[:-1]
        exact = base[:-1] + b' ' * (lr.MAX_LINE_BYTES - len(base) - 1) + b'}\n'
        self.assertEqual(len(exact), lr.MAX_LINE_BYTES)
        self.assertEqual(self.receive(exact)['text'], 'x')
        over = base[:-1] + b' ' * (lr.MAX_LINE_BYTES - len(base)) + b'}\n'
        self.assertEqual(len(over), lr.MAX_LINE_BYTES + 1)
        self.assertEqual(self.receive(over), 'request_too_large')

    def test_escapes_that_overflow_the_line_are_refused(self):
        # 4096 control characters fit the text bound but not the line (\u0001 is 6 bytes).
        self.assertEqual(self.receive(frame('\x01' * 4096)), 'request_too_large')

    def test_endless_line_is_refused_without_reading_it_all(self):
        huge = b'{"epoch":"' + EPOCH.encode() + b'","type":"final","text":"' + b'a' * (1024 * 1024)
        for via in ('thread', 'file'):
            with self.subTest(via=via):
                self.assertEqual(self.receive(huge, via=via), 'request_too_large')

    def test_boundary_text_reaches_the_classifier_and_is_held(self):
        from haejo.live_intent import classify
        seen = []
        def spy(text, *, final=True, **kw):
            seen.append(len(text.encode()))
            return classify(text, final=final, **kw)
        pipes = Pipes(); self.addCleanup(pipes.close)
        driver = FakeDriver()
        def feed():
            os.write(pipes.in_w, frame('"' * 4096)); pipes.close_input()
        writer = threading.Thread(target=feed, daemon=True); writer.start()
        channel = lr.LiveChannel(pipes.in_r, pipes.out_w, EPOCH)
        with tempfile.TemporaryDirectory() as tmp:
            session = lr.LiveSession(ARGS, driver, channel, classify=spy, select=select_by_identifier,
                                     flow_directory=os.path.join(tmp, 'absent'))
            self.assertEqual(session.run()[0], 'held')
        writer.join(5)
        self.assertEqual(seen, [4096])
        self.assertEqual(driver.calls, [])


class PreviewTests(SessionHarness):
    def test_partials_reuse_one_snapshot_and_never_act(self):
        driver = FakeDriver()
        mapping = {('p1', False): Intent('hold', reason='partial', query='haejo-live-trip-amount', amount=5),
                   ('p2', False): Intent('hold', reason='partial', query='haejo-live-trip-amount', amount=50)}
        self.pipes.write(req('partial', 'p1'), close=False)
        s = self.session(driver, mapping)
        s._handle(s.channel.receive(s.deadline))
        s._handle(req('partial', 'p2'))
        out = self.pipes.replies()
        self.assertEqual([(r['state'], r['reason'], r['amount']) for r in out],
                         [('preview', 'target_preview', 5), ('preview', 'target_preview', 50)])
        self.assertEqual(out[0]['target_frame'], [10.0, 60.0, 100.0, 22.0])
        self.assertEqual(driver.names(), ['observe', 'release_targets'])   # one look, lease yielded at once
        self.assertEqual(driver.observes()[0][2], {'unhide': False, '_settle_after_action': False})
        self.assertTrue(all('token' not in r for r in out))

    def test_queued_partials_are_coalesced(self):
        driver = FakeDriver()
        mapping = {('p1', False): Intent('hold', reason='partial', query='haejo-live-trip-amount'),
                   ('p2', False): Intent('hold', reason='partial', query='haejo-live-trip-submit')}
        self.pipes.write(req('partial', 'p1'), req('partial', 'p2'))
        self.assertEqual(self.session(driver, mapping).run(), ('stopped', 'input_closed'))
        out = self.pipes.replies()
        self.assertEqual([r['state'] for r in out], ['preview', 'stopped'])
        self.assertEqual(out[0]['label'], '제출')

    def test_empty_or_unresolved_partials(self):
        driver = FakeDriver()
        mapping = {('a', False): Intent('hold', reason='partial', amount=5000),
                   ('b', False): Intent('hold', reason='partial', query='nothing-here'),
                   ('c', False): Intent('stop')}
        for text, reason in (('a', 'listening'), ('b', 'target_not_found'), ('c', 'stop_heard')):
            with self.subTest(text=text):
                self.setUp()
                s = self.session(driver, mapping)
                s._handle(req('partial', text))
                out = self.pipes.replies()
                self.assertEqual((out[0]['state'], out[0]['reason']), ('preview', reason))
                self.assertNotIn('target_frame', out[0])
        self.assertEqual(driver.acts(), [])

    def test_partial_effectful_kind_is_only_a_preview(self):
        driver = FakeDriver()
        self.pipes.write(req('partial', SECRET_TEXT))
        self.session(driver, {(SECRET_TEXT, False): AMOUNT[SECRET_TEXT]}).run()
        self.assertNotIn('confirm', [r['state'] for r in self.pipes.replies()])
        self.assertEqual(driver.acts(), [])


class AmountCardTests(SessionHarness):
    def applying(self, driver):
        def apply(d, action):
            d.items[0]['value'] = action['value']
            d.items[0]['binding'] = binding(999)
        driver.after_act = apply
        return driver

    def test_release_rescope_reobserve_dispatch_once_and_verify(self):
        driver = self.applying(FakeDriver())
        s, card = self.offer(driver, AMOUNT)
        self.assertEqual((card['kind'], card['amount'], card['previous'], card['label'], card['reason']),
                         ('set_amount', 5000, 1200, '교통비 금액', 'awaiting_confirmation'))
        self.assertTrue(lr.TOKEN_RE.fullmatch(card['token']))
        # the app is released before the person decides
        self.assertEqual(driver.names(), ['observe', 'release_targets'])
        done, out = self.confirm(s, card['token'])
        self.assertTrue(done)
        self.assertEqual((out[-1]['state'], out[-1]['reason']), ('verified', 'value_matched'))
        self.assertEqual(driver.names(), ['observe', 'release_targets', 'scope_window', 'observe', 'act', 'observe'])
        _, obs_id, target, action, kwargs = driver.acts()[0]
        self.assertEqual((obs_id, target), ('o2', SAFARI))   # the fresh post-approval observation
        self.assertEqual(action, {'name': 'set_value', 'element_index': 1, 'value': '5000'})
        self.assertEqual(kwargs, {'risk_class': 'confirm', 'intent_text': '', 'approved': True,
                                  'live_binding': binding(2)})
        self.assertIsNone(s.card)

    def test_release_failure_offers_no_card(self):
        for reply in ({'type': 'targets_released'}, {'type': 'error', 'error': 'target_release_unavailable'}, None):
            with self.subTest(reply=reply):
                self.setUp()
                driver = FakeDriver(release_reply=reply or {'type': 'x'})
                self.pipes.write(req('final', SECRET_TEXT))
                self.assertEqual(self.session(driver, AMOUNT).run(), ('error', 'release_failed'))
                self.assertTrue(all('token' not in r for r in self.pipes.replies()))
                self.assertEqual(driver.acts(), [])

    def test_rescope_refused(self):
        driver = FakeDriver()
        s, card = self.offer(driver, AMOUNT)
        driver.scope_window = lambda t, w: {'type': 'error', 'error': 'window_scope_changed'}
        done, out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['reason'], 'window_scope_unavailable')
        self.assertEqual(driver.acts(), [])

    def test_wrong_token_burns_card(self):
        driver = FakeDriver()
        s, card = self.offer(driver, AMOUNT)
        done, out = self.confirm(s, 'b' * 32)
        self.assertEqual(out[-1]['reason'], 'token_invalid')
        self.assertIsNone(s.card)
        self.assertEqual(driver.acts(), [])

    def test_changed_target_between_card_and_confirm(self):
        mutations = {
            'binding': lambda d: d.items[0].update(binding=binding(55)),
            'label': lambda d: d.items[0].update(label='식비 금액'),
            'frame': lambda d: d.items[0].update(frame=[10, 61, 100, 22]),
            'value': lambda d: d.items[0].update(value='1300'),
            'window': lambda d: setattr(d, 'window_moved', True),
            'incomplete': lambda d: setattr(d, 'complete', False),
            'gone': lambda d: d.items.pop(0),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                self.setUp()
                driver = FakeDriver()
                original = driver.observe
                def observe(target, _o=original, _d=driver, **kw):
                    r = _o(target, **kw)
                    if getattr(_d, 'window_moved', False):
                        r['live']['window_frame'] = [5, 0, 800, 600]
                    return r
                driver.observe = observe
                s, card = self.offer(driver, AMOUNT)
                mutate(driver)
                done, out = self.confirm(s, card['token'])
                self.assertEqual(out[-1]['state'], 'error')
                self.assertIn(out[-1]['reason'], ('target_changed', 'snapshot_incomplete'))
                self.assertEqual(driver.acts(), [])

    def test_expired_before_and_during_reobserve(self):
        now = [100.0]
        driver = FakeDriver()
        s, card = self.offer(driver, AMOUNT, clock=lambda: now[0])
        now[0] += lr.CARD_SECONDS + 1
        done, out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['reason'], 'confirmation_expired')
        self.setUp()
        now = [100.0]
        driver = FakeDriver()
        s, card = self.offer(driver, AMOUNT, clock=lambda: now[0])
        driver.on_observe = lambda d: now.__setitem__(0, now[0] + lr.CARD_SECONDS)
        done, out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['reason'], 'confirmation_expired')
        self.assertEqual(driver.acts(), [])

    def test_input_or_close_just_before_act_cancels(self):
        for how, reason in (('line', 'superseded'), ('close', 'input_closed')):
            with self.subTest(how=how):
                self.setUp()
                driver = FakeDriver()
                s, card = self.offer(driver, AMOUNT)
                def late(d, _how=how):
                    if len(d.observes()) == 2:      # during the post-approval observation
                        if _how == 'line':
                            os.write(self.pipes.in_w, json.dumps(req('confirm', card['token'])).encode() + b'\n')
                        else:
                            self.pipes.close_input()
                driver.on_observe = late
                done, out = self.confirm(s, card['token'])
                self.assertEqual((out[-1]['state'], out[-1]['reason']), ('stopped', reason))
                self.assertEqual(driver.acts(), [])

    def test_speech_after_card_is_never_a_yes(self):
        for kind in ('partial', 'final'):
            with self.subTest(kind=kind):
                self.setUp()
                driver = FakeDriver()
                s, card = self.offer(driver, AMOUNT | {'네': Intent('submit')})
                self.assertTrue(s._handle(req(kind, '네')))
                self.assertEqual(self.pipes.replies()[-1]['reason'], 'superseded')
                self.assertEqual(driver.acts(), [])

    def test_act_exception_is_unknown_and_not_retried(self):
        driver = FakeDriver(act_raises=True)
        s, card = self.offer(driver, AMOUNT)
        done, out = self.confirm(s, card['token'])
        self.assertEqual((out[-1]['state'], out[-1]['reason']), ('unknown', 'dispatch_unknown'))
        self.assertEqual(len(driver.acts()), 1)
        self.assertNotIn('secret', json.dumps(out))

    def test_not_started_refusal_and_ambiguous_reply(self):
        for reply, state in (({'type': 'error', 'error': 'aborted_by_user', 'effect': 'not_started'}, 'error'),
                             ({'type': 'error', 'error': 'x', 'effect': 'unknown'}, 'unknown'),
                             ({'type': 'weird'}, 'unknown')):
            with self.subTest(reply=reply):
                self.setUp()
                driver = FakeDriver(act_reply=reply)
                s, card = self.offer(driver, AMOUNT)
                done, out = self.confirm(s, card['token'])
                self.assertEqual(out[-1]['state'], state)
                self.assertEqual(len(driver.acts()), 1)

    def test_readback_requires_same_unique_complete_target(self):
        cases = {
            'unchanged': (lambda d, a: None, 'dispatched', 'readback_mismatch'),
            'incomplete': (lambda d, a: (d.items[0].update(value=a['value']), setattr(d, 'complete', False)),
                           'dispatched', 'readback_uncertain'),
            'duplicate': (lambda d, a: (d.items[0].update(value=a['value']),
                                        d.items.append(item(8, 'AXTextField', '교통비 금액', 'haejo-live-trip-amount', a['value']))),
                          'dispatched', 'readback_uncertain'),
            'moved_index': (lambda d, a: d.items[0].update(value=a['value'], index=11), 'dispatched', 'readback_uncertain'),
            'unbound': (lambda d, a: d.items[0].update(value=a['value'], binding=''), 'dispatched', 'readback_uncertain'),
            'matched': (lambda d, a: d.items[0].update(value=a['value'], binding=binding(77)), 'verified', 'value_matched'),
        }
        for name, (after, state, reason) in cases.items():
            with self.subTest(name=name):
                self.setUp()
                driver = FakeDriver()
                driver.after_act = after
                s, card = self.offer(driver, AMOUNT)
                done, out = self.confirm(s, card['token'])
                self.assertEqual((out[-1]['state'], out[-1]['reason']), (state, reason))


class FinalRefusalTests(SessionHarness):
    def run_final(self, driver, mapping, text=SECRET_TEXT, **kw):
        self.pipes.write(req('final', text))
        outcome = self.session(driver, mapping, **kw).run()
        return outcome, self.pipes.replies()

    def assertHeld(self, driver, mapping, reason, **kw):
        outcome, out = self.run_final(driver, mapping, **kw)
        self.assertEqual((out[0]['state'], out[0]['reason']), ('held', reason), out)
        self.assertEqual(driver.acts(), [])
        self.assertNotIn('release_targets', driver.names()[:-1])
        self.assertTrue(all('token' not in r for r in out))

    def test_incomplete_snapshot_holds(self):
        self.assertHeld(FakeDriver(complete=False), AMOUNT, 'snapshot_incomplete')

    def test_non_amount_secure_disabled_unbound(self):
        cases = [item(1, 'AXTextField', '메모', 'a'), item(1, 'AXSecureTextField', '금액', 'a'),
                 item(1, 'AXTextField', '금액', 'a', enabled=False), item(1, 'AXTextField', '금액', 'a', bind='')]
        for it in cases:
            with self.subTest(it=it['role'] + it['label']):
                self.setUp()
                self.assertHeld(FakeDriver([it]), {SECRET_TEXT: Intent('set_amount', query='a', amount=1)},
                                'target_not_eligible')

    def test_password_like_amount_label_is_sensitive(self):
        items = [item(1, 'AXTextField', 'Amount password', 'pw-amount')]
        self.assertHeld(FakeDriver(items), {SECRET_TEXT: Intent('set_amount', query='pw-amount', amount=1)},
                        'sensitive_target')

    def test_duplicate_identifier_is_ambiguous(self):
        items = [item(1, 'AXTextField', '금액', 'dup'), item(2, 'AXTextField', '금액', 'dup')]
        self.assertHeld(FakeDriver(items), {SECRET_TEXT: Intent('set_amount', query='dup', amount=1)}, 'target_ambiguous')

    def test_missing_or_oversize_amount(self):
        for amount in (None, 0, -5, 10 ** 12, True):
            with self.subTest(amount=amount):
                self.setUp()
                self.assertHeld(FakeDriver(), {SECRET_TEXT: Intent('set_amount', query='haejo-live-trip-amount', amount=amount)},
                                'amount_missing')

    def test_write_never_inferred_without_name_or_row(self):
        for intent in (Intent('set_amount', amount=5000), Intent('set_amount', query='adjacent', relative=True, amount=5)):
            with self.subTest(intent=intent.query):
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, {SECRET_TEXT: intent})
                self.assertEqual((out[0]['state'], out[0]['reason']), ('held', 'row_required'))
                self.assertEqual(driver.calls, [])

    def test_final_mutation_never_gets_the_preview_anchor(self):
        seen = []
        def spy(snapshot, intent, *, anchor=None, pointer=None):
            seen.append((intent.kind, anchor))
            return select_by_identifier(snapshot, intent)
        driver = FakeDriver()
        mapping = {('p', False): Intent('hold', reason='partial', query='haejo-live-trip-amount')} | AMOUNT
        self.pipes.write(req('partial', 'p'), close=False)
        s = self.session(driver, mapping, select=spy)
        s._handle(s.channel.receive(s.deadline))
        self.assertIsNone(s.anchor)          # label differs from the query: not a named anchor
        s.anchor = select_by_identifier({'items': driver.items}, Intent('x', query='haejo-live-trip-amount'))
        s._handle(req('final', SECRET_TEXT))
        self.assertEqual(seen[-1], ('set_amount', None))

    def test_hold_reason_allow_list_only(self):
        class Odd(str):
            pass
        cases = [(r, lr.HOLD_REPLY_REASONS[r]) for r in lr.HOLD_REPLY_REASONS]
        cases += [(r, 'needs_clarification') for r in (
            # ('deictic' and 'row_label_unsupported' unguarded go to agent review:
            # test_form_holds_go_to_agent_review_only_unguarded.)
            '', 'malformed', 'empty', 'acknowledgement', 'question', 'quoted',
            # Near misses of the two exact classifier codes stay generic holds:
            # only the exact 'unsupported' str goes to agent review (tested below).
            'unsupported ', ' unsupported', 'Unsupported', 'UNSUPPORTED', 'unsupported\n', 'unsupported_intent',
            'unsupported_x', 'unknown_flow ', 'Unknown_flow', 'unknown_flows', 'unknown', 'ｕnsupported',
            Odd('unsupported'), Odd('unknown_flow'), b'unsupported', ['unknown_flow'], ('unsupported',),
            'row_label_unsupported ', 'Row_label_unsupported', 'row_label', 'deictic ', 'Deictic', 'deictics',
            Odd('deictic'), Odd('row_label_unsupported'), Odd('question'), b'deictic', ('quoted',),
            'needs_clarification', 'row_required', 'negated ', 'NEGATED',
            'malformed_amount\n', SECRET_TEXT, 'x' * 5000, '\ud800', None, 7, ['negated'],
            {'negated': 1}, Odd('negated'),
            # Near misses of the two scroll/survey codes stay generic.
            'scroll_unit_required ', ' scroll_unit_required', 'Scroll_unit_required', 'SCROLL_UNIT_REQUIRED',
            'scroll_unit_required\n', 'scroll_unit', 'scroll_unit_required_x', 'number_without_role\x00',
            'number_without_role ', 'Number_without_role', 'number_without_roles', 'number_with_role',
            'ｎumber_without_role', Odd('scroll_unit_required'), Odd('number_without_role'),
            b'scroll_unit_required', ['number_without_role'], ('scroll_unit_required',),
            {'number_without_role': 1})]
        self.assertEqual(set(lr.HOLD_REPLY_REASONS.values()),
                         {'malformed_amount', 'row_required', 'negated', 'incomplete_correction',
                          'scroll_unit_required', 'number_without_role', 'unknown_flow'})
        # A general instruction is no longer a hold: it has no held code at all.
        self.assertNotIn('unsupported', lr.HOLD_REPLY_REASONS)
        self.assertNotIn('unsupported_intent', lr.LIVE_HELD_ERRORS)
        self.assertEqual(lr.HOLD_REPLY_REASONS['unknown_flow'], 'unknown_flow')
        self.assertEqual(lr.HOLD_REPLY_REASONS['scroll_unit_required'], 'scroll_unit_required')
        self.assertEqual(lr.HOLD_REPLY_REASONS['number_without_role'], 'number_without_role')
        for raw, reason in cases:
            with self.subTest(raw=repr(raw)[:40]):
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('hold', reason=raw)})
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': reason}])
                self.assertEqual(outcome, ('held', reason))
                self.assertEqual(driver.calls, [])
                self.assertNotIn('secret', json.dumps(out))

    def test_exact_unsupported_hold_goes_to_agent_review(self):
        # Only the exact classifier code with nothing guarded, whatever benign fields it
        # carries: three keys, nothing local.
        for extra in ({}, dict(query=SECRET_TEXT, row=2, amount=5000, relative=True)):
            with self.subTest(clean=sorted(extra)):
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('hold', reason='unsupported', **extra)})
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
                self.assertEqual(outcome, ('review', 'agent_review'))
                self.assertEqual(driver.calls, [])
        # A submit guard or a correction keeps it a local, static hold (only exact False is
        # unguarded), as for the form holds: no review, no words, nothing local.
        for extra in (dict(corrected=True), dict(submit_forbidden=True), dict(corrected=True, submit_forbidden=True),
                      dict(query=SECRET_TEXT, row=2, amount=5000, relative=True, corrected=True),
                      dict(corrected=1), dict(submit_forbidden=None)):
            with self.subTest(guarded=sorted(extra)):
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('hold', reason='unsupported', **extra)})
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'needs_clarification'}])
                self.assertEqual(outcome, ('held', 'needs_clarification'))
                self.assertEqual(driver.calls, [])
                self.assertNotIn('secret', json.dumps(out))
        # A saved-Flow phrase stays a Flow question even if the second look says "unsupported".
        def flow_then_unsupported(text, *, final=True, flows=None):
            return Intent('hold', reason='unsupported' if flows else 'unknown_flow')
        self.setUp()
        driver = FakeDriver()
        s = self.session(driver, {})
        s._classify, s._flow_names = flow_then_unsupported, lambda: ['경비 정산']
        self.pipes.write(req('final', SECRET_TEXT))
        self.assertEqual(s.run(), ('held', 'unknown_flow'))
        self.assertEqual(self.pipes.replies(), [{'epoch': EPOCH, 'state': 'held', 'reason': 'unknown_flow'}])
        self.assertEqual(driver.calls, [])
        # The same code on another kind is never agent review.
        self.setUp()
        driver = FakeDriver()
        outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('undo', reason='unsupported')})
        self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'undo_unsupported'}])
        self.assertEqual(driver.calls, [])

    def test_form_holds_go_to_agent_review_only_unguarded(self):
        # A row inside a name or a pointer with a kind is how a person speaks, not a
        # danger: the agent reviews it. A submit guard or a correction keeps it held,
        # and only an exact False counts as unguarded.
        for raw in ('row_label_unsupported', 'deictic'):
            for extra, state in (({}, 'review'), (dict(query=SECRET_TEXT, row=2, relative=True), 'review'),
                                 (dict(corrected=True), 'held'), (dict(submit_forbidden=True), 'held'),
                                 (dict(corrected=1), 'held'), (dict(submit_forbidden=None), 'held'),
                                 (dict(corrected=True, submit_forbidden=True), 'held')):
                with self.subTest(raw=raw, extra=sorted(extra), state=state):
                    self.setUp()
                    driver = FakeDriver()
                    outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('hold', reason=raw, **extra)})
                    reason = 'agent_review' if state == 'review' else 'needs_clarification'
                    self.assertEqual(out, [{'epoch': EPOCH, 'state': state, 'reason': reason}])
                    self.assertEqual(outcome, (state, reason))
                    self.assertEqual(driver.calls, [])
                    self.assertNotIn('secret', json.dumps(out))
        # A pointer word said alone gives an agent nothing to do: still the generic hold.
        for text in ('여기', '이거?', ' 여기 ', '여기.', '그거', '지금', '뭐?'):
            with self.subTest(bare=text):
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, {text: Intent('hold', reason='deictic')}, text=text)
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'needs_clarification'}])
                self.assertEqual(driver.calls, [])

    def two_looks(self, first, under):
        """A classifier answering ``first``, then ``under`` for the same words without "?" or quotes."""
        seen = []

        def classify(text, *, final=True):
            seen.append((text, final))
            if len(seen) > 1 and isinstance(under, Exception):
                raise under
            return first if len(seen) == 1 else under
        return classify, seen

    def test_question_and_quoted_forms_go_to_review_by_what_they_say(self):
        """'question'/'quoted' hold an effectful sentence for its form only. The same words
        without "?" or quotes decide: a read, a scroll or an amount the agent may draft for
        review; a submit, undo, Flow, stop or any hold keeps the local held answer."""
        review = (Intent('set_amount', row=2, amount=5000), Intent('set_amount', amount=50000),
                  Intent('scroll'), Intent('locate', query='저장'), Intent('survey'))
        held = (Intent('submit'), Intent('submit', row=2), Intent('undo'), Intent('flow', flow_name='월말 정산'),
                Intent('stop'), Intent('hold', reason='unsupported'), Intent('hold', reason='negated'),
                Intent('hold', reason='question'), Intent('hold', reason='quoted'),
                Intent('hold', reason='split_number'), Intent('hold', reason='unknown_flow'),
                Intent('set_amount', row=2, amount=5000, corrected=True),
                Intent('set_amount', amount=5000, submit_forbidden=True),
                Intent('locate', query='저장', submit_forbidden=None), Intent('scroll', corrected=1),
                Intent('set_amount '), Intent('Scroll'), Intent('located'), None, RuntimeError('second look failed'))
        text = '“' + SECRET_TEXT + '”？'
        for raw in ('question', 'quoted'):
            for under, state in [(u, 'review') for u in review] + [(u, 'held') for u in held]:
                with self.subTest(raw=raw, under=repr(under)[:60], state=state):
                    self.setUp()
                    driver = FakeDriver()
                    classify, seen = self.two_looks(Intent('hold', reason=raw), under)
                    self.pipes.write(req('final', text))
                    outcome = self.session(driver, classify=classify).run()
                    out = self.pipes.replies()
                    reason = 'agent_review' if state == 'review' else 'needs_clarification'
                    self.assertEqual(out, [{'epoch': EPOCH, 'state': state, 'reason': reason}])
                    self.assertEqual(outcome, (state, reason))
                    self.assertEqual(driver.calls, [])          # nothing observed, offered or done
                    self.assertNotIn('secret', json.dumps(out))
                    # One second look, final, at the same words with the form marks dropped.
                    self.assertEqual(len(seen), 2, seen)
                    self.assertEqual(seen[0], (text, True))
                    again, final = seen[1]
                    self.assertIs(final, True)
                    self.assertEqual(again.strip(), SECRET_TEXT)
                    self.assertFalse(set(again) & set('?？"\'“”‘’「」『』`'), again)
        # A question or quote that is already guarded or a correction is never looked at again.
        for extra in (dict(corrected=True), dict(submit_forbidden=True), dict(submit_forbidden=None)):
            with self.subTest(guarded=sorted(extra)):
                self.setUp()
                driver = FakeDriver()
                classify, seen = self.two_looks(Intent('hold', reason='question', **extra),
                                                Intent('set_amount', row=2, amount=5000))
                self.pipes.write(req('final', text))
                self.assertEqual(self.session(driver, classify=classify).run(), ('held', 'needs_clarification'))
                self.assertEqual(len(seen), 1)
                self.assertEqual(driver.calls, [])

    def test_review_frame_is_exactly_three_keys(self):
        fields = dict(label='저장', kind='submit', row=2, amount=5000, token='c' * 32, reference='d' * 64,
                      target_frame=[1, 2, 3, 4], window_frame=[0, 0, 800, 600], counts={'button': 1})
        self.assertEqual(lr.make_reply(EPOCH, 'review', 'agent_review', **fields),
                         {'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'})
        # Review carries only its one code; any other reason is an internal error, never a review.
        for reason in ('unsupported_intent', 'target_not_found', 'agent_reviews', 'needs_clarification'):
            with self.subTest(reason=reason):
                self.assertEqual(lr.make_reply(EPOCH, 'review', reason, **fields),
                                 {'epoch': EPOCH, 'state': 'error', 'reason': 'internal_error'})

    def test_scroll_without_amount_and_number_without_kind_hold_with_their_own_code(self):
        """Real classifier, real session: a scroll said without its amount and a
        number said without its kind each end on their own static code, never a
        card, a look or an act, never the generic row/amount guidance."""
        from haejo.live_intent import classify
        # A bare up/down scroll goes to agent review (see the test below); one with a
        # count, a vague amount or a modifier keeps the static hold.
        cases = [('아래로 3번 스크롤해 줘', 'scroll_unit_required'), ('위로 많이 스크롤해 줘', 'scroll_unit_required'),
                 ('scroll down 3 times', 'scroll_unit_required'), ('scroll up a lot', 'scroll_unit_required'),
                 ('2번 어디야', 'number_without_role'),
                 ('3번 보여 줘', 'number_without_role'), ('where is number 2', 'number_without_role')]
        for text, reason in cases:
            with self.subTest(text=text):
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, None, text=text, classify=classify)
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': reason}])
                self.assertEqual(outcome, ('held', reason))
                self.assertEqual(driver.calls, [])
                self.assertNotIn(text, json.dumps(out, ensure_ascii=False))

    def test_hold_codes_after_a_partial_never_reach_a_card(self):
        """Spoken path: partials first, then the ambiguous final. Whatever the
        partials previewed, the directive ends held with no card and no act."""
        from haejo.live_intent import classify
        for partial, final, reason in (('아래로 3번', '아래로 3번 스크롤해 줘', 'scroll_unit_required'),
                                       ('위로 많이', '위로 많이 스크롤해 줘', 'scroll_unit_required'),
                                       ('2번', '2번 어디야', 'number_without_role')):
            with self.subTest(final=final):
                self.setUp()
                driver = FakeDriver()
                self.pipes.write(req('partial', partial), req('final', final))
                outcome = self.session(driver, classify=classify).run()
                out = self.pipes.replies()
                self.assertEqual(outcome, ('held', reason))
                self.assertEqual(out[-1], {'epoch': EPOCH, 'state': 'held', 'reason': reason})
                self.assertTrue(all(r['state'] in ('preview', 'located', 'held') for r in out), out)
                self.assertFalse(any('token' in r or r['state'] == 'confirm' for r in out), out)
                self.assertEqual(driver.acts(), [])

    BARE_SCROLLS = ('아래로 스크롤해 줘', '위로 스크롤해 주세요', 'scroll down', 'scroll up',
                    '아래로 스크롤해 주세요', '위로 스크롤해 줘', '아래로 스크롤해줘', 'Scroll Down')

    def test_bare_scroll_direction_goes_to_agent_review(self):
        """Real classifier, real session: an up/down scroll said with no amount is an
        ordinary request the agent drafts and the person reviews; nothing local runs."""
        from haejo.live_intent import classify
        for text in self.BARE_SCROLLS:
            with self.subTest(text=text):
                intent = classify(text, final=True)
                self.assertEqual((intent.kind, intent.reason), ('hold', 'scroll_unit_required'))
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, None, text=text, classify=classify)
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
                self.assertEqual(outcome, ('review', 'agent_review'))
                self.assertEqual(driver.calls, [])
                self.assertNotIn(text, json.dumps(out, ensure_ascii=False))
        # After partials the final is still review, with no card and no act.
        for partial, final in (('아래로', '아래로 스크롤해 줘'), ('scroll', 'scroll up')):
            with self.subTest(final=final):
                self.setUp()
                driver = FakeDriver()
                self.pipes.write(req('partial', partial), req('final', final))
                outcome = self.session(driver, classify=classify).run()
                out = self.pipes.replies()
                self.assertEqual(outcome, ('review', 'agent_review'))
                self.assertEqual(out[-1], {'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'})
                self.assertFalse(any('token' in r or r['state'] == 'confirm' for r in out), out)
                self.assertEqual(driver.acts(), [])

    def test_only_the_bare_scroll_direction_leaves_the_scroll_hold(self):
        """Every other scroll_unit_required sentence keeps the static hold, and a
        guard or an odd reason or text keeps even the bare one held."""
        from haejo.live_intent import classify
        held = ('아래로 3번 스크롤해 줘', '위로 많이 스크롤해 줘', '아래로 10퍼센트 스크롤해 줘', '아래로 좀 스크롤해 줘',
                '조금 더 아래로 스크롤해 줘', '맨 아래로 스크롤', '밑으로 스크롤해 줘', '아래로 스크롤', '아래로 스크롤해',
                'scroll down 3 times', 'scroll up a lot', 'please scroll down', 'scroll down please',
                '아래로 스크롤해 줘?', '"아래로 스크롤해 줘"', '아래로 스크롤해 줘!', '아래로, 스크롤해 줘',
                '아래로 스크롤해 줘 아니 위로 스크롤해 줘', '아래로 스크롤하지 마',
                'scroll down no scroll up', "don't scroll down", '아래로 스크롤해 줘 제출해 줘')
        unit_held = []
        for text in held:
            with self.subTest(text=text):
                intent = classify(text, final=True)
                self.assertFalse(lr._form_review(intent, text, classify))
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, None, text=text, classify=classify)
                self.assertFalse(any('token' in r or r['state'] == 'confirm' for r in out), out)
                self.assertEqual(driver.acts(), [])
                if (intent.kind, intent.reason) == ('hold', 'scroll_unit_required'):
                    unit_held.append(text)
                    self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'scroll_unit_required'}])
                    self.assertEqual(outcome, ('held', 'scroll_unit_required'))
                    self.assertEqual(driver.calls, [])
        for text in ('아래로 3번 스크롤해 줘', '위로 많이 스크롤해 줘', 'scroll down 3 times', '아래로 스크롤해 줘?',
                     '"아래로 스크롤해 줘"', '아래로 스크롤해 줘!'):
            self.assertIn(text, unit_held)
        for text in ('아래로 스크롤해 줘 아니 위로 스크롤해 줘', '아래로 스크롤하지 마', "don't scroll down"):
            intent = classify(text, final=True)
            self.assertEqual(intent.kind, 'hold', text)
            self.assertNotEqual(intent.reason, 'unsupported', text)
        class Odd(str):
            pass
        for text in self.BARE_SCROLLS[:4]:
            for intent in (Intent('hold', reason='scroll_unit_required', corrected=True),
                           Intent('hold', reason='scroll_unit_required', submit_forbidden=True),
                           Intent('hold', reason=Odd('scroll_unit_required')),
                           Intent('hold', reason='scroll_unit_required '), Intent('scroll', reason='scroll_unit_required')):
                with self.subTest(text=text, intent=intent):
                    self.assertFalse(lr._form_review(intent, text, classify))
            self.assertTrue(lr._form_review(Intent('hold', reason='scroll_unit_required'), text, classify))
        for text in (None, b'scroll down', '아래로 스크롤해 줘' + ' ' * 40, '아래로\x00스크롤해 줘'):
            with self.subTest(text=repr(text)):
                self.assertFalse(lr._form_review(Intent('hold', reason='scroll_unit_required'), text, classify))

    def test_missing_hold_reason_is_generic(self):
        @dataclass(frozen=True)
        class Bare:
            kind: str
        driver = FakeDriver()
        outcome, out = self.run_final(driver, {SECRET_TEXT: Bare('hold')})
        self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'needs_clarification'}])
        self.assertEqual(driver.calls, [])

    def test_undo_flow_hold_stop(self):
        for kind, state, reason in (('undo', 'held', 'undo_unsupported'), ('flow', 'held', 'flow_unavailable'),
                                    ('hold', 'held', 'needs_clarification'), ('stop', 'stopped', 'user_stop')):
            with self.subTest(kind=kind):
                self.setUp()
                driver = FakeDriver()
                outcome, out = self.run_final(driver, {SECRET_TEXT: Intent(kind)})
                self.assertEqual((out[0]['state'], out[0]['reason']), (state, reason))
                self.assertEqual(driver.calls, [])

    def test_locate(self):
        driver = FakeDriver()
        outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('locate', query='haejo-live-trip-submit')})
        self.assertEqual(out[0]['state'], 'located')
        self.assertEqual(out[0]['target_frame'], [10.0, 100.0, 100.0, 22.0])
        self.assertEqual(driver.acts(), [])

    def test_observation_without_live_or_wrong_epoch(self):
        outcome, out = self.run_final(FakeDriver(live=False), AMOUNT)
        self.assertEqual(out[0]['reason'], 'live_unsupported')
        self.setUp()
        driver = FakeDriver()
        original = driver.observe
        def wrong(target, **kw):
            r = original(target, **kw); r['live']['epoch'] = 'c' * 32; return r
        driver.observe = wrong
        outcome, out = self.run_final(driver, AMOUNT)
        self.assertEqual(out[0]['reason'], 'target_changed')

    def test_malformed_items(self):
        bad = expense_items()
        bad[0]['binding'] = 'XYZ'
        outcome, out = self.run_final(FakeDriver(bad), AMOUNT)
        self.assertEqual(out[0]['reason'], 'snapshot_malformed')

    def test_selector_disagreeing_with_snapshot(self):
        def lying(snapshot, intent, *, anchor=None, pointer=None):
            return Cand(1, 'AXTextField', 'haejo-live-trip-amount', '교통비 금액', (10, 60, 100, 22), binding(77), '', 1, None, True)
        def raising(snapshot, intent, *, anchor=None, pointer=None):
            raise ValueError(SECRET_TEXT)
        for select in (lying, raising):
            with self.subTest(select=select.__name__):
                self.setUp()
                outcome, out = self.run_final(FakeDriver(), AMOUNT, select=select)
                self.assertEqual(out[0]['reason'], 'target_not_found')

    def test_no_text_echo_anywhere(self):
        outcome, out = self.run_final(FakeDriver(), AMOUNT)
        self.assertNotIn('비밀메모', json.dumps(out, ensure_ascii=False))

    def test_eof_and_deadline(self):
        driver = FakeDriver()
        self.pipes.write()
        self.assertEqual(self.session(driver).run(), ('stopped', 'input_closed'))
        self.setUp()
        self.assertEqual(self.session(driver, session_seconds=0.05).run(), ('stopped', 'deadline'))
        self.assertEqual(driver.calls, [])

    def test_confirm_without_card(self):
        self.pipes.write(req('confirm', 'a' * 32))
        self.assertEqual(self.session(FakeDriver()).run(), ('error', 'token_invalid'))


class SubmitTests(FinalRefusalTests):
    def test_card_names_the_paired_amount_and_click_is_never_verified(self):
        driver = FakeDriver()
        # Even a page that looks like it printed a receipt is not proof.
        driver.after_act = lambda d, a: d.items.append(item(9, 'AXStaticText', '접수', 'haejo-live-trip-receipt', bind=''))
        s, card = self.offer(driver, SUBMIT)
        self.assertEqual((card['kind'], card['amount'], card['label'], card['reason']),
                         ('submit', 1200, '교통비 금액', 'awaiting_demo_submit'))
        self.assertEqual((s.card.pair.index, s.card.pair.binding), (1, binding(2)))
        done, out = self.confirm(s, card['token'])
        self.assertEqual((out[-1]['state'], out[-1]['reason']), ('dispatched', 'click_delivered_unverified'))
        self.assertEqual(driver.names(), ['observe', 'release_targets', 'scope_window', 'observe', 'act'])
        _, _, _, action, kwargs = driver.acts()[0]
        self.assertEqual(action, {'name': 'click', 'element_index': 2})
        self.assertEqual(kwargs['live_binding'], binding(3))
        self.assertNotIn('submit_authorized', kwargs)

    def test_paired_amount_changed_before_confirm(self):
        for change in ({'value': '9999', 'binding': binding(42)}, {'label': '식비 금액'}, {'frame': [10, 70, 100, 22]}):
            with self.subTest(change=sorted(change)):
                self.setUp()
                driver = FakeDriver()
                s, card = self.offer(driver, SUBMIT)
                driver.items[0].update(change)
                done, out = self.confirm(s, card['token'])
                self.assertEqual(out[-1]['reason'], 'target_changed')
                self.assertEqual(driver.acts(), [])

    def test_not_safari_never_submits(self):
        self.args = lr.LiveArgs('com.google.Chrome', 4242, 77, EPOCH)
        driver = FakeDriver()
        outcome, out = self.run_final(driver, SUBMIT)
        self.assertEqual((out[0]['state'], out[0]['reason']), ('held', 'submit_not_supported'))
        self.assertEqual(driver.calls, [])

    def test_non_fixture_submit_refused(self):
        cases = [
            [item(1, 'AXTextField', '금액', 'haejo-live-trip-amount', '5'), item(2, 'AXButton', '보내기', 'haejo-live-trip-submit')],
            [item(1, 'AXTextField', '금액', 'other-amount', '5'), item(2, 'AXButton', '제출', 'haejo-live-trip-submit')],
            [item(1, 'AXTextField', '금액', 'haejo-live-trip-amount', '0'), item(2, 'AXButton', '제출', 'haejo-live-trip-submit')],
            [item(2, 'AXButton', 'Submit', 'checkout-submit')],
        ]
        for items in cases:
            with self.subTest(items=[i['identifier'] for i in items]):
                self.setUp()
                query = items[-1]['identifier']
                driver = FakeDriver(items)
                outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('submit', query=query)})
                self.assertEqual(out[0]['state'], 'held')
                self.assertIn(out[0]['reason'], ('submit_not_supported', 'amount_mismatch'))
                self.assertEqual(driver.acts(), [])

    def test_spoken_amount_must_match_pair(self):
        self.assertHeld(FakeDriver(), {SECRET_TEXT: Intent('submit', query='haejo-live-trip-submit', amount=5)},
                        'amount_mismatch')

    def test_submit_forbidden_flag(self):
        driver = FakeDriver()
        outcome, out = self.run_final(driver, {SECRET_TEXT: Intent('submit', query='haejo-live-trip-submit',
                                                                    submit_forbidden=True)})
        self.assertEqual((out[0]['state'], out[0]['reason']), ('held', 'submit_forbidden'))
        self.assertEqual(driver.calls, [])


def two_rows():
    def it(i, role, label, ident, value, x, y, b):
        return {'index': i, 'role': role, 'label': label, 'identifier': ident, 'frame': [x, y, 120, 24],
                'focused': False, 'enabled': True, 'binding': binding(b) if b else '', 'value': value}
    return [it(1, 'AXTextField', '교통비 금액', 'haejo-live-trip-amount', '1200', 100, 100, 1),
            it(2, 'AXButton', '제출', 'haejo-live-trip-submit', '', 300, 100, 2),
            it(4, 'AXTextField', '식비 금액', 'haejo-live-food-amount', '800', 100, 200, 3),
            it(5, 'AXButton', '제출', 'haejo-live-food-submit', '', 300, 200, 4),
            it(6, 'AXButton', '저장', 'save', '', 100, 300, 0),
            it(7, 'AXButton', '닫기', 'close', '', 300, 300, 0)]


class RealClassifierSelectorTests(SessionHarness):
    """The real deterministic Korean classifier and selector, unadapted."""
    def setUp(self):
        super().setUp()
        try:
            from haejo.live_intent import classify
            from haejo.live_screen import select
        except ImportError:
            self.skipTest('live_intent/live_screen not integrated yet')
        self.real = dict(classify=classify, select=select)

    def real_session(self, driver, **kw):
        return self.session(driver, **self.real, **kw)

    def held_reply(self, text):
        """One final utterance through the real classifier: the single reply and the driver."""
        driver = FakeDriver()
        self.pipes.write(req('final', text))
        outcome = self.real_session(driver).run()
        out = self.pipes.replies()
        self.assertEqual(len(out), 1, out)
        self.assertEqual(outcome, (out[0]['state'], out[0]['reason']))
        return out[0], driver

    def test_held_final_tells_which_part_to_say_again(self):
        # Real Korean finals that cannot be acted on; each gets a fixed, actionable code.
        cases = (
            ('금액을 오 만원으로', 'malformed_amount'),          # split number: "오 만" is 5만 or 오+만?
            ('금액을 3천-4천원으로', 'malformed_amount'),        # a range, never a guess
            ('금액을 5천 3백만원으로', 'malformed_amount'),
            ('금액을 천만으로', 'malformed_amount'),             # bare unit without 원
            ('금액을 3.5만원으로', 'malformed_amount'),
            ('금액을 5천달러로', 'malformed_amount'),
            ('5000원', 'row_required'),                          # amount with no field or row
            ('이 액수 입력하지 마', 'negated'),
            ('아니요', 'negated'),
            ('아니 그거 말고', 'incomplete_correction'),
            ('2번 행 금액을 3000원으로 아니', 'incomplete_correction'),
            ('2번 행 금액을 3000원으로 아니 잠깐', 'incomplete_correction'),
            ('2번 행 금액을 3천원으로, 아니 3번', 'incomplete_correction'),
        )
        for text, reason in cases:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.held_reply(text)
                self.assertEqual(reply, {'epoch': EPOCH, 'state': 'held', 'reason': reason})
                self.assertEqual(driver.calls, [])        # no observation, no act, nothing guessed

    def test_unsupported_goes_to_review_and_unknown_flow_says_so(self):
        # A sentence Live has no local kind for goes to agent review; a saved-Flow
        # phrase with no such saved name (no store) keeps its own static hold.
        # Either way nothing is observed or done.
        for text, state, reason in (('날씨 알려줘', 'review', 'agent_review'),
                                    ('금액 5천에서 6천 사이로', 'review', 'agent_review'),
                                    ('저장 버튼 눌러 줘', 'review', 'agent_review'),
                                    ('이 페이지를 요약해 줘', 'review', 'agent_review'),
                                    ('결제 플로우 실행해 줘', 'held', 'unknown_flow')):
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.held_reply(text)
                self.assertEqual(reply, {'epoch': EPOCH, 'state': state, 'reason': reason})
                self.assertEqual(driver.calls, [])

    def test_other_holds_stay_generic(self):
        # Not on the list (an acknowledgement, a bare pointer word): the generic code.
        for text in ('네', '여기'):
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.held_reply(text)
                self.assertEqual(reply, {'epoch': EPOCH, 'state': 'held', 'reason': 'needs_clarification'})
                self.assertEqual(driver.calls, [])

    # Spoken finals the local grammar holds only for their form ("?" from a rising tone,
    # quotes, a row inside a name, a pointer with a kind), each with the classifier's code.
    FORM_REVIEW_FINALS = (('맨 위로 스크롤해 줘?', 'question'), ('맨 위로 가 줘？', 'question'),
                          ('scroll to the top?', 'question'), ('금액을 5만 원으로 바꿔 줘?', 'question'),
                          ('"맨 위로 스크롤해 줘"', 'quoted'), ('‘아래로 조금 스크롤해 줘’', 'quoted'),
                          ('“금액을 5만 원으로 바꿔 줘”', 'quoted'),
                          ('두 번째 줄 제출 버튼 어디야', 'row_label_unsupported'),
                          ('이 링크 어디야', 'deictic'))
    # The same forms around a submit, an undo, a guard, a negation or a correction: held as before.
    FORM_HELD_FINALS = (('제출해?', 'question', 'needs_clarification'),
                        ('"제출해 줘"', 'quoted', 'needs_clarification'),
                        ("'두 번째 줄 제출해 줘'", 'quoted', 'needs_clarification'),
                        ('되돌려?', 'question', 'needs_clarification'),
                        ('「되돌려 줘」', 'quoted', 'needs_clarification'),
                        ('제출하지 마 금액을 5만 원으로 바꿔 줘?', 'question', 'needs_clarification'),
                        ('금액을 5만 원으로 바꾸지 마?', 'negated', 'negated'),
                        ('2번 행 금액을 3000원으로 아니?', 'incomplete_correction', 'incomplete_correction'),
                        ('여기', 'deictic', 'needs_clarification'),
                        ('이거?', 'deictic', 'needs_clarification'))

    def test_spoken_form_holds_go_to_agent_review(self):
        from haejo.live_intent import classify
        for text, code in self.FORM_REVIEW_FINALS:
            with self.subTest(text=text):
                intent = classify(text, final=True)
                self.assertEqual((intent.kind, intent.reason, intent.corrected, intent.submit_forbidden),
                                 ('hold', code, False, False))
                self.setUp()
                reply, driver = self.held_reply(text)
                self.assertEqual(reply, {'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'})
                self.assertEqual(driver.calls, [])        # no look, no card, no input

    def test_spoken_form_holds_around_submit_undo_and_guards_stay_held(self):
        from haejo.live_intent import classify
        for text, code, reason in self.FORM_HELD_FINALS:
            with self.subTest(text=text):
                self.assertEqual((classify(text, final=True).kind, classify(text, final=True).reason),
                                 ('hold', code))
                self.setUp()
                reply, driver = self.held_reply(text)
                self.assertEqual(reply, {'epoch': EPOCH, 'state': 'held', 'reason': reason})
                self.assertEqual(driver.calls, [])

    def test_joined_digit_dates_and_line_counts_review_but_amount_ranges_hold(self):
        # Digits joined by "-" or "~" are classified by what they qualify: a date
        # ("2026-12-22") or a line count ("2~3줄") is an ordinary request handed to agent
        # review with no observation or action, the same as a Korean date ("12월 22일").
        # The same joined shape on an amount ("3천~5천원") stays an exact malformed-amount
        # hold, also with no driver calls.
        for text in ('2026-12-22 일정 알려줘', '이 페이지를 2~3줄로 요약해 줘', '12월 22일 일정 알려줘'):
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.held_reply(text)
                self.assertEqual(reply, {'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'})
                self.assertEqual(driver.calls, [])
        for text in ('2번 행 금액을 3천~5천원으로', '금액 3천~5천 사이로'):
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.held_reply(text)
                self.assertEqual(reply, {'epoch': EPOCH, 'state': 'held', 'reason': 'malformed_amount'})
                self.assertEqual(driver.calls, [])

    def test_partial_row_preview_yields_frame(self):
        driver = FakeDriver(two_rows())
        s = self.real_session(driver)
        s._handle(req('partial', '2번 행 금액을 3000원으로'))
        out = self.pipes.replies()
        self.assertEqual((out[0]['state'], out[0]['reason'], out[0]['row'], out[0]['amount']),
                         ('preview', 'target_preview', 2, 3000))
        self.assertEqual(out[0]['target_frame'], [100.0, 200.0, 120.0, 24.0])
        self.assertEqual(driver.acts(), [])

    def test_row_amount_card_then_single_dispatch(self):
        driver = FakeDriver(two_rows())
        driver.after_act = lambda d, a: d.items[2].update(value=a['value'], binding=binding(90))
        s, card = self.offer(driver, None, '2번 행 금액을 3000원으로', **self.real)
        self.assertEqual((card['row'], card['amount'], card['previous'], card['label']), (2, 3000, 800, '식비 금액'))
        done, out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['state'], 'verified')
        self.assertEqual([a[3] for a in driver.acts()], [{'name': 'set_value', 'element_index': 4, 'value': '3000'}])

    def test_reordered_rows_before_confirm(self):
        driver = FakeDriver(two_rows())
        s, card = self.offer(driver, None, '2번 행 금액을 3000원으로', **self.real)
        # The two rows swap places: row 2 is now a different field.
        driver.items[0]['frame'], driver.items[2]['frame'] = driver.items[2]['frame'], driver.items[0]['frame']
        driver.items[1]['frame'], driver.items[3]['frame'] = driver.items[3]['frame'], driver.items[1]['frame']
        done, out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['reason'], 'target_changed')
        self.assertEqual(driver.acts(), [])

    def test_row_submit_card_and_unverified_click(self):
        driver = FakeDriver(two_rows())
        s, card = self.offer(driver, None, '1번 행 제출해줘', **self.real)
        self.assertEqual((card['kind'], card['row'], card['amount'], card['label']), ('submit', 1, 1200, '교통비 금액'))
        done, out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['state'], 'dispatched')
        self.assertEqual([a[3] for a in driver.acts()], [{'name': 'click', 'element_index': 2}])

    def test_unnamed_amount_and_unrowed_submit_offer_nothing(self):
        for text in ('금액을 5000원으로', '5000원으로 바꿔', '제출해줘', '제출하지 마'):
            with self.subTest(text=text):
                self.setUp()
                driver = FakeDriver(two_rows())
                self.pipes.write(req('final', text))
                self.real_session(driver).run()
                out = self.pipes.replies()
                self.assertEqual(out[0]['state'], 'held')
                self.assertEqual(driver.acts(), [])

    def test_relative_preview_does_not_walk(self):
        driver = FakeDriver(two_rows())
        s = self.real_session(driver)
        s._handle(req('partial', '저장 버튼 찾아줘'))
        self.assertEqual(s.anchor.label, '저장')
        for _ in range(3):
            s._handle(req('partial', '옆에 거'))
        out = self.pipes.replies()
        self.assertEqual([r.get('label') for r in out], ['저장', '닫기', '닫기', '닫기'])
        self.assertEqual(s.anchor.label, '저장')

    def test_stop_partial_and_final(self):
        driver = FakeDriver(two_rows())
        self.pipes.write(req('partial', '멈춰'), req('final', '멈춰'))
        self.assertEqual(self.real_session(driver).run(), ('stopped', 'user_stop'))
        self.assertEqual(driver.calls, [])


class ReferenceTests(SessionHarness):
    """Follow-up locate across directives: a passive digest, never authority."""

    def setUp(self):
        super().setUp()
        from haejo.live_intent import classify
        from haejo.live_screen import select
        self.real = dict(classify=classify, select=select)

    def run_text(self, driver, text, reference=None, *, kind='final', **kw):
        message = req(kind, text)
        if reference is not None:
            message['reference'] = reference
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)
        self.pipes.write(message)
        s = self.session(driver, **{**self.real, **kw})
        s.run()
        return self.pipes.replies()[0]

    def located(self, driver):
        reply = self.run_text(driver, '식비 금액 어디야?')
        self.assertEqual((reply['state'], reply['kind'], reply['label']), ('located', 'locate', '식비 금액'))
        self.assertTrue(lr.BINDING_RE.fullmatch(reply['reference']))
        return reply['reference']

    def rebind(self, driver):
        """A new directive: the helper binds the same elements anew for its own epoch."""
        for n, it in enumerate(driver.items):
            if it['binding']:
                it['binding'] = binding(1000 + n)

    def test_next_directive_finds_the_neighbour_with_no_pointer_or_focus(self):
        for words in ('아니, 오른쪽 거', '그거 말고 옆에 거'):
            with self.subTest(words=words):
                driver = FakeDriver(two_rows())
                reference = self.located(driver)
                self.rebind(driver)
                reply = self.run_text(driver, words, reference)
                self.assertEqual((reply['state'], reply['label']), ('located', '제출'))
                self.assertEqual(reply['target_frame'], [300.0, 200.0, 120.0, 24.0])
                self.assertNotIn('reference', reply)        # no step-through chain
                self.assertEqual(driver.acts(), [])

    def test_partial_preview_uses_the_reference_too(self):
        driver = FakeDriver(two_rows())
        reference = self.located(driver)
        reply = self.run_text(driver, '아니, 오른쪽 거', reference, kind='partial')
        self.assertEqual((reply['state'], reply['label']), ('preview', '제출'))
        self.assertNotIn('reference', reply)

    def test_changed_or_moved_target_is_stale_and_never_falls_back_to_focus(self):
        changes = {'value': lambda d: d.items[2].update(value='900'),
                   'label': lambda d: d.items[2].update(label='식비 금액 '),
                   'frame': lambda d: d.items[2].update(frame=[100, 201, 120, 24]),
                   'gone': lambda d: d.items.pop(2),
                   'duplicate': lambda d: d.items.append(dict(d.items[2], index=40, frame=[100, 400, 120, 24]))}
        for name, change in changes.items():
            with self.subTest(name=name):
                driver = FakeDriver(two_rows())
                reference = self.located(driver)
                change(driver)
                driver.items[0]['focused'] = True           # focus exists, must not be used
                for kind, expected in (('final', ('held', 'reference_stale')),
                                       ('partial', ('preview', 'target_not_found'))):
                    reply = self.run_text(driver, '아니, 오른쪽 거', reference, kind=kind)
                    self.assertEqual((reply['state'], reply['reason']), expected)
                    self.assertNotIn('target_frame', reply)

    def test_window_moved_is_stale(self):
        driver = FakeDriver(two_rows())
        reference = self.located(driver)
        original = driver.observe
        def moved(target, **kw):
            r = original(target, **kw)
            r['live']['window_frame'] = [1, 0, 800, 600]
            return r
        driver.observe = moved
        self.assertEqual(self.run_text(driver, '아니, 오른쪽 거', reference)['reason'], 'reference_stale')

    def test_without_reference_relative_uses_fresh_focus_only(self):
        # Uncorrected relative words may use fresh focus; a correction never does.
        driver = FakeDriver(two_rows())
        self.assertEqual(self.run_text(driver, '오른쪽 거')['state'], 'held')
        driver.items[0]['focused'] = True
        self.assertEqual(self.run_text(driver, '오른쪽 거')['label'], '제출')
        reply = self.run_text(driver, '아니, 오른쪽 거')
        self.assertEqual((reply['state'], reply['reason'], reply['kind']), ('held', 'no_reference', 'locate'))
        self.assertNotIn('target_frame', reply)

    def test_non_relative_and_deictic_ignore_the_reference(self):
        driver = FakeDriver(two_rows())
        reference = self.located(driver)
        reply = self.run_text(driver, '저장 버튼 어디야', reference)
        self.assertEqual((reply['state'], reply['label']), ('located', '저장'))
        driver.items[5]['focused'] = True                     # 닫기 has focus
        reply = self.run_text(driver, '이거 어디야', reference)
        self.assertEqual((reply['state'], reply['label']), ('located', '닫기'))

    def test_writes_never_consult_the_reference(self):
        seen = []
        def spy(snapshot, intent, *, anchor=None, pointer=None):
            seen.append(anchor)
            return self.real['select'](snapshot, intent, anchor=anchor, pointer=pointer)
        driver = FakeDriver(two_rows())
        reference = self.located(driver)
        reply = self.run_text(driver, '2번 행 금액을 3000원으로', reference, select=spy)
        self.assertEqual((reply['state'], reply['row'], reply['amount'], reply['previous']), ('confirm', 2, 3000, 800))
        self.assertEqual(seen, [None])
        self.assertNotIn('reference', reply)
        held = self.run_text(driver, '금액을 5000원으로', reference)
        self.assertEqual((held['state'], held['reason']), ('held', 'row_required'))

    def test_same_utterance_named_anchor_takes_precedence(self):
        driver = FakeDriver(two_rows())
        reference = self.located(driver)                      # points at 식비 금액
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)
        s = self.session(driver, **self.real)
        s._handle(req('partial', '저장 버튼 찾아줘'))
        message = req('final', '옆에 거')
        message['reference'] = reference
        s._handle(message)
        self.assertEqual(self.pipes.replies()[-1]['label'], '닫기')

    def test_digest_ignores_epoch_and_binding_but_not_scope(self):
        live = {'complete': True, 'window_frame': [0, 0, 800, 600], 'items': two_rows()}
        it = live['items'][2]
        a = lr.reference_digest(ARGS, live, it)
        self.assertEqual(a, lr.reference_digest(lr.LiveArgs(ARGS.bundle, ARGS.pid, ARGS.window_id, 'b' * 32),
                                                live, dict(it, binding=binding(9))))
        for other in (lr.LiveArgs('com.example.Other', ARGS.pid, ARGS.window_id, EPOCH),
                      lr.LiveArgs(ARGS.bundle, 1, ARGS.window_id, EPOCH),
                      lr.LiveArgs(ARGS.bundle, ARGS.pid, 78, EPOCH)):
            self.assertNotEqual(a, lr.reference_digest(other, live, it))
        self.assertIsNone(lr.reference_digest(ARGS, dict(live, complete=False), it))
        self.assertIsNone(lr.reference_digest(ARGS, live, dict(it, identifier='')))
        self.assertIsNone(lr.reference_digest(ARGS, live, dict(it, label='\ud800')))

    def test_reference_never_reaches_the_driver(self):
        driver = FakeDriver(two_rows())
        reference = self.located(driver)
        self.run_text(driver, '아니, 오른쪽 거', reference)
        self.assertNotIn(reference, repr(driver.calls))


class ReferenceWireTests(unittest.TestCase):
    def parse(self, raw):
        r, w = os.pipe()
        try:
            os.write(w, raw + b'\n')
            os.close(w)
            w = None
            try:
                return lr.LiveChannel(r, r, EPOCH).receive(lr.time.monotonic() + 2)
            except lr.ChannelInvalid as exc:
                return exc.reason
        finally:
            os.close(r)
            if w is not None:
                os.close(w)

    def with_reference(self, message, value):
        message = dict(message)
        message['reference'] = value
        return json.dumps(message).encode()

    def test_optional_reference_on_text_requests_only(self):
        ref = 'c' * 64
        for kind in ('partial', 'final'):
            self.assertEqual(self.parse(self.with_reference(req(kind, 'x'), ref))['reference'], ref)
            self.assertNotIn('reference', self.parse(json.dumps(req(kind, 'x')).encode()))
        self.assertEqual(self.parse(self.with_reference(req('confirm', 'a' * 32), ref)), 'request_unsupported')

    def test_malformed_reference_rejected(self):
        for bad in ('C' * 64, 'c' * 63, 'c' * 65, 'g' * 64, None, 64, ['c' * 64], 'ｃ' * 64, ''):
            with self.subTest(bad=bad):
                self.assertEqual(self.parse(self.with_reference(req('final', 'x'), bad)), 'request_malformed')

    def test_surrogate_epoch_and_deep_nesting_are_refused_gracefully(self):
        raw = b'{"epoch":"\\ud800","type":"final","text":"x"}'
        self.assertEqual(self.parse(raw), 'epoch_mismatch')
        deep = b'[' * 8000 + b']' * 8000
        self.assertLess(len(deep) + 1, lr.MAX_LINE_BYTES)
        self.assertEqual(self.parse(deep), 'request_malformed')
        head = b'{"epoch":"' + EPOCH.encode() + b'","type":"final","text":"x","reference":'
        self.assertEqual(self.parse(head + b'[' * 5000 + b']' * 5000 + b'}'), 'request_malformed')

    def test_reply_carries_reference_only_when_located_locate(self):
        ref = 'd' * 64
        self.assertEqual(lr.make_reply(EPOCH, 'located', 'x', kind='locate', reference=ref)['reference'], ref)
        for state, kind in (('preview', 'locate'), ('confirm', 'set_amount'), ('held', 'locate'),
                            ('located', None), ('verified', 'set_amount')):
            self.assertNotIn('reference', lr.make_reply(EPOCH, state, 'x', kind=kind, reference=ref))
        self.assertNotIn('reference', lr.make_reply(EPOCH, 'located', 'x', kind='locate', reference='D' * 64))


class PreviewPreviousTests(SessionHarness):
    def test_preview_shows_current_value_beside_spoken_amount(self):
        from haejo.live_intent import classify
        from haejo.live_screen import select
        driver = FakeDriver(two_rows())
        s = self.session(driver, classify=classify, select=select)
        s._handle(req('partial', '2번 행 금액을 3000원으로'))
        s._handle(req('partial', '2번 행'))
        out = self.pipes.replies()
        self.assertEqual((out[0]['amount'], out[0]['previous']), (3000, 800))
        self.assertNotIn('previous', out[1])                  # no proposed amount, no comparison
        self.assertEqual(driver.acts(), [])


class LeaseTests(SessionHarness):
    """No lease is held while the person thinks or speaks; every later look re-pins."""

    PART = {('p', False): Intent('hold', reason='partial', query='haejo-live-trip-amount'),
            ('none', False): Intent('hold', reason='partial', query='nothing-here'),
            ('quiet', False): Intent('hold', reason='partial')}

    def test_preview_releases_even_when_not_found_and_final_repins(self):
        driver = FakeDriver()
        s = self.session(driver, self.PART | AMOUNT)
        s._handle(req('partial', 'none'))
        self.assertEqual(driver.names(), ['observe', 'release_targets'])
        self.assertTrue(s._handle(req('final', SECRET_TEXT)) is False)       # a card
        self.assertEqual(driver.names(), ['observe', 'release_targets', 'scope_window', 'observe',
                                          'release_targets'])
        s._handle(req('confirm', s.card.token))
        self.assertEqual(driver.names()[5:7], ['scope_window', 'observe'])
        self.assertEqual(len(driver.acts()), 1)

    def test_cached_and_quiet_previews_touch_nothing(self):
        driver = FakeDriver()
        s = self.session(driver, self.PART)
        s._handle(req('partial', 'quiet'))
        self.assertEqual(driver.calls, [])
        s._handle(req('partial', 'p'))
        s._handle(req('partial', 'p'))                    # within the cache: no observe, no lease
        self.assertEqual(driver.names(), ['observe', 'release_targets'])

    def test_failed_release_after_preview_aborts(self):
        driver = FakeDriver(release_reply={'type': 'error', 'error': 'target_release_unavailable'})
        self.assertEqual(self.scripted(driver).run(), ('error', 'release_failed'))
        self.assertEqual(driver.names(), ['observe', 'release_targets'])     # the final never ran

    def test_failed_repin_aborts_without_looking(self):
        driver = FakeDriver()
        driver.scope_window = lambda t, w: {'type': 'error', 'error': 'window_scope_changed'}
        self.assertEqual(self.scripted(driver).run(), ('error', 'window_scope_unavailable'))
        self.assertEqual(driver.names(), ['observe', 'release_targets'])
        self.assertEqual(driver.acts(), [])

    def scripted(self, driver):
        """A partial that is handled on its own, then the final (no coalescing)."""
        s = self.session(driver, self.PART | AMOUNT)
        script = [req('partial', 'p'), req('final', SECRET_TEXT)]
        def receive(deadline, clock=None):
            if not script:
                raise lr.ChannelClosed()
            return script.pop(0)
        s.channel.receive, s.channel.pending = receive, lambda: False
        return s

    def test_late_message_past_the_directive_deadline_is_not_handled(self):
        now = [0.0]
        driver = FakeDriver()
        s = self.session(driver, AMOUNT, clock=lambda: now[0])
        self.pipes.write(req('final', SECRET_TEXT))
        original = s.channel.receive
        def late(deadline, clock=None):
            message = original(deadline, clock=lambda: 0.0)
            now[0] = lr.SESSION_SECONDS + 1
            return message
        s.channel.receive = late
        self.assertEqual(s.run(), ('stopped', 'deadline'))
        self.assertEqual(driver.calls, [])

    def test_durations(self):
        self.assertEqual((lr.SESSION_SECONDS, lr.CARD_SECONDS), (170.0, 30.0))


class ReplyBoundsTests(unittest.TestCase):
    def test_frames(self):
        ok = [[-1_000_000, 1_000_000, 100_000, 1]]
        bad = [[1_000_001, 0, 1, 1], [0, 0, 0, 1], [0, 0, 1, 100_001], [0, 0, -1, 1],
               [10 ** 400, 0, 1, 1], [0, 0, float('inf'), 1], [True, 0, 1, 1], [0, 0, 1]]
        for frame in ok:
            self.assertIn('target_frame', lr.make_reply(EPOCH, 'preview', 'x', target_frame=frame))
        for frame in bad:
            with self.subTest(frame=frame):
                reply = lr.make_reply(EPOCH, 'preview', 'x', target_frame=frame, window_frame=frame)
                self.assertNotIn('target_frame', reply)
                self.assertNotIn('window_frame', reply)

    def test_numbers(self):
        reply = lr.make_reply(EPOCH, 'preview', 'x', row=100_000, number=9_999, amount=0, previous=999_999_999_999)
        self.assertEqual((reply['row'], reply['number'], reply['amount'], reply['previous']),
                         (100_000, 9_999, 0, 999_999_999_999))
        reply = lr.make_reply(EPOCH, 'preview', 'x', row=0, number=10_000, amount=10 ** 12, previous=-1)
        self.assertFalse({'row', 'number', 'amount', 'previous'} & set(reply))
        self.assertNotIn('row', lr.make_reply(EPOCH, 'preview', 'x', row=100_001))

    def test_labels_whole_or_absent(self):
        self.assertEqual(lr.make_reply(EPOCH, 'preview', 'x', label='가' * 170)['label'], '가' * 170)   # 510 bytes
        for label in ('가' * 171, 'a' * 513, 'a\x00', 'a‮b', 'a​b', 'a ', 'a ', 'a\ud800',
                      '﻿금액', 'a\nb', '', 5):
            with self.subTest(label=repr(label)[:20]):
                self.assertNotIn('label', lr.make_reply(EPOCH, 'preview', 'x', label=label))

    def test_reason_codes(self):
        for reason in ('a' * 65, 'Upper', 'ünicode', 'a-b', '', '1a'):
            self.assertEqual(lr.make_reply(EPOCH, 'held', reason)['reason'], 'internal_error')
        self.assertEqual(lr.make_reply(EPOCH, 'held', 'a' * 64)['reason'], 'a' * 64)

    def test_obs_id_bounds(self):
        def obs(obs_id):
            reply = FakeDriver().observe(SAFARI)
            reply['obs_id'] = obs_id
            return lr.live_snapshot(reply, ARGS)[2]
        self.assertIsNone(obs('o' * 128))
        self.assertIsNone(obs('가' * 42))                  # 126 bytes
        for bad in ('o' * 129, '가' * 43, 'a\ud800', '', 7):
            with self.subTest(bad=repr(bad)[:20]):
                self.assertEqual(obs(bad), 'snapshot_malformed')


class LabelGateTests(SessionHarness):
    def test_card_needs_a_whole_safe_label(self):
        for label in ('금액‮', '금액' * 100, 'Amount '):
            with self.subTest(label=repr(label)[:20]):
                self.setUp()
                items = [item(1, 'AXTextField', label, 'amt', '100')]
                driver = FakeDriver(items)
                self.pipes.write(req('final', SECRET_TEXT))
                self.session(driver, {SECRET_TEXT: Intent('set_amount', query='amt', amount=5)}).run()
                out = self.pipes.replies()
                self.assertEqual((out[0]['state'], out[0]['reason']), ('held', 'label_unavailable'))
                self.assertNotIn('token', out[0])
                self.assertNotIn('release_targets', driver.names())
                self.assertEqual(driver.acts(), [])


class RunLiveTests(unittest.TestCase):
    argv = [SAFARI, '4242', '77']

    def run_live(self, driver, lines, **kw):
        pipes = Pipes()
        self.addCleanup(pipes.close)
        pipes.write(*lines)
        made = []
        def make(argv):
            made.append(list(argv))
            return driver
        with mock.patch.dict(os.environ, ENV, clear=False):
            code = lr.run_live(kw.pop('argv', self.argv), make_driver=make, read_fd=pipes.in_r, write_fd=pipes.out_w,
                               preflight=kw.pop('preflight', lambda: {'verdict': 'ready'}), platform='darwin',
                               classify=kw.pop('classify', classify_by(AMOUNT)), select=select_by_identifier,
                               flow_directory=os.path.join(tempfile.gettempdir(), 'haejo-live-test-no-flows'), **kw)
        return code, pipes.replies(), made

    def test_inherited_helper_scoped_and_released(self):
        driver = FakeDriver()
        code, out, made = self.run_live(driver, [req('final', SECRET_TEXT)])
        self.assertEqual(made, [['--helper']])
        self.assertEqual(driver.calls[0], ('scope_window', SAFARI, 77))
        self.assertEqual(driver.calls[-1], ('release_targets',))
        self.assertEqual([r['state'] for r in out], ['confirm', 'stopped'])
        self.assertEqual(code, 0)

    def test_locked_session_refused_before_helper(self):
        for verdict, reason in (('session_locked', 'session_locked'), ('unknown_lock', 'session_unknown')):
            with self.subTest(verdict=verdict):
                code, out, made = self.run_live(FakeDriver(), [], preflight=lambda v=verdict: {'verdict': v})
                self.assertEqual((code, out[0]['reason'], made), (1, reason, []))

    def test_scope_refused(self):
        driver = FakeDriver()
        driver.scope_window = lambda t, w: {'type': 'error', 'error': 'window_scope_unavailable'}
        code, out, made = self.run_live(driver, [req('final', SECRET_TEXT)])
        self.assertEqual((code, out[0]['reason']), (2, 'window_scope_unavailable'))
        self.assertEqual(driver.observes(), [])

    def test_helper_unavailable_and_busy(self):
        from haejo.helper import HelperUnavailable, HelperLeaseRefused
        for exc, reason in ((HelperUnavailable('x ' + SECRET_TEXT), 'helper_unavailable'),
                            (HelperLeaseRefused('helper_busy'), 'helper_busy')):
            pipes = Pipes(); self.addCleanup(pipes.close); pipes.write()
            def make(argv, exc=exc):
                raise exc
            with mock.patch.dict(os.environ, ENV):
                code = lr.run_live(self.argv, make_driver=make, read_fd=pipes.in_r, write_fd=pipes.out_w,
                                   preflight=lambda: {'verdict': 'ready'}, platform='darwin')
            out = pipes.replies()
            self.assertEqual((code, out[0]['reason']), (2, reason))
            self.assertNotIn('secret', json.dumps(out))

    def test_unexpected_exception_reports_nothing_sensitive(self):
        driver = FakeDriver()
        def boom(text, *, final=True):
            raise ValueError(SECRET_TEXT)
        stderr = io.StringIO()
        with mock.patch('sys.stderr', stderr):
            code, out, _ = self.run_live(driver, [req('final', SECRET_TEXT)], classify=boom)
        self.assertEqual((code, out[-1]['state'], out[-1]['reason']), (1, 'error', 'internal_error'))
        self.assertNotIn('secret', json.dumps(out) + stderr.getvalue())
        self.assertEqual(driver.calls[-1], ('release_targets',))

    def test_exception_after_dispatch_is_unknown_never_error(self):
        driver = FakeDriver()
        def readback_crash(d):
            if d.acts():
                raise KeyError(SECRET_TEXT)
        driver.on_observe = readback_crash
        session = {}
        real_session = lr.LiveSession
        def capture(*a, **k):
            session['s'] = real_session(*a, **k)
            return session['s']
        pipes = Pipes(); self.addCleanup(pipes.close)
        pipes.write(req('final', SECRET_TEXT), close=False)
        # The confirm is sent once the card is read.
        def make(argv):
            return driver
        original_offer = real_session._offer
        def offer_then_confirm(self_, card, reason, **fields):
            r = original_offer(self_, card, reason, **fields)
            os.write(pipes.in_w, json.dumps(req('confirm', card.token)).encode() + b'\n')
            return r
        with mock.patch.dict(os.environ, ENV), mock.patch.object(real_session, '_offer', offer_then_confirm), \
                mock.patch.object(real_session, '_readback', side_effect=RuntimeError(SECRET_TEXT)):
            code = lr.run_live(self.argv, make_driver=make, read_fd=pipes.in_r, write_fd=pipes.out_w,
                               preflight=lambda: {'verdict': 'ready'}, platform='darwin',
                               classify=classify_by(AMOUNT), select=select_by_identifier)
        out = pipes.replies()
        self.assertEqual((code, out[-1]['state'], out[-1]['reason']), (1, 'unknown', 'dispatch_unknown'))
        self.assertEqual(len(driver.acts()), 1)

    def test_invalid_args_send_nothing_and_never_connect(self):
        made = []
        pipes = Pipes(); self.addCleanup(pipes.close); pipes.write()
        with mock.patch.dict(os.environ, ENV):
            code = lr.run_live(self.argv + [EPOCH], make_driver=made.append, read_fd=pipes.in_r,
                               write_fd=pipes.out_w, preflight=lambda: {'verdict': 'ready'}, platform='darwin')
        self.assertEqual((code, pipes.replies(), made), (2, [], []))

    def test_non_darwin_refused(self):
        pipes = Pipes(); self.addCleanup(pipes.close); pipes.write()
        with mock.patch.dict(os.environ, ENV):
            code = lr.run_live(self.argv, make_driver=lambda a: self.fail('connected'), read_fd=pipes.in_r,
                               write_fd=pipes.out_w, preflight=lambda: {'verdict': 'ready'}, platform='win32')
        self.assertEqual((code, pipes.replies()[0]['reason']), (2, 'unsupported_platform'))


class TerminalOrderTests(unittest.TestCase):
    """The real connection writes its one terminal frame only after cleanup.

    A menu thread answers previews and cards as they arrive and, like the menu
    app, closes both pipes the instant a terminal frame shows up. At that moment
    the helper lease must already be released and the task result recorded.
    """
    argv = [SAFARI, '4242', '77']
    TERMINAL = ('located', 'held', 'stopped', 'verified', 'dispatched', 'unknown', 'error')

    def run_menu(self, driver, script, *, log_raises=False, **kw):
        import threading, select as select_mod
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        events, frames = [], []

        class Log:
            def task_result(self, result):
                events.append(('task_result', result['status']))
                if log_raises:
                    raise OSError('disk full ' + SECRET_TEXT)
        if driver is not None:
            real_release = driver.release_targets
            def release():
                reply = real_release()
                events.append(('released',))
                return reply
            driver.release_targets = release

        def menu():
            fds = {'in': in_w, 'out': out_r}
            def send(message):
                os.write(fds['in'], json.dumps(message, ensure_ascii=False).encode() + b'\n')
            def close():
                for key in ('in', 'out'):
                    try:
                        os.close(fds[key])
                    except OSError:
                        pass
            try:
                steps = list(script)
                if steps and steps[0][0] == 'send':
                    send(steps.pop(0)[1])
                buf = b''
                while True:
                    ready, _, _ = select_mod.select([out_r], [], [], 10)
                    if not ready:
                        events.append(('menu_timeout',)); return
                    chunk = os.read(out_r, 65536)
                    if not chunk:
                        return
                    buf += chunk
                    while b'\n' in buf:
                        line, buf = buf.split(b'\n', 1)
                        frame = json.loads(line)
                        frames.append(frame)
                        events.append(('frame', frame['state']))
                        if frame['state'] in self.TERMINAL:
                            return              # close at once, as the menu does
                        if steps:
                            kind, value = steps.pop(0)
                            send(req('confirm', frame['token']) if kind == 'confirm' else value)
                            if kind == 'confirm':
                                continue        # input stays open: EOF would cancel
                        if not steps and fds['in'] >= 0:
                            os.close(fds['in']); fds['in'] = -1
            finally:
                close()

        real_send = lr.LiveChannel.send
        def written(channel, state, reason, **fields):
            events.append(('written', state))       # in the runtime's thread, before the bytes go out
            return real_send(channel, state, reason, **fields)

        thread = threading.Thread(target=menu, daemon=True)
        thread.start()
        make = kw.pop('make_driver', None) or (lambda argv: driver)
        with mock.patch.dict(os.environ, ENV), mock.patch.object(lr.LiveChannel, 'send', written):
            code = lr.run_live(self.argv, make_driver=make, read_fd=in_r, write_fd=out_w,
                               preflight=kw.pop('preflight', lambda: {'verdict': 'ready'}), platform='darwin',
                               classify=kw.pop('classify', classify_by(AMOUNT)), select=select_by_identifier,
                               log=Log(), flow_directory=os.path.join(tempfile.gettempdir(), 'haejo-live-test-no-flows'),
                               **kw)
        thread.join(15)
        self.assertFalse(thread.is_alive())
        for fd in (in_r, out_w):
            os.close(fd)
        self.assertNotIn(('menu_timeout',), events)
        terminals = [f for f in frames if f['state'] in self.TERMINAL]
        self.assertEqual(len(terminals), 1, frames)
        self.assertIs(frames[-1], terminals[0])
        writes = [e for e in events if e[0] == 'written']
        self.assertEqual(writes[-1], ('written', terminals[0]['state']))
        self.assertEqual(len([w for w in writes if w[1] in self.TERMINAL]), 1)
        before = events[:events.index(writes[-1])]
        if driver is not None:
            self.assertEqual(before[-1], ('released',), events)
        self.assertEqual([e for e in events if e[0] == 'task_result'],
                         [e for e in before if e[0] == 'task_result'])
        self.assertEqual(len([e for e in events if e[0] == 'task_result']), 1)
        self.assertNotIn('secret', json.dumps(frames))
        return code, frames, events

    def verified_driver(self):
        driver = FakeDriver()
        driver.after_act = lambda d, a: d.items[0].update(value=a['value'], binding=binding(500))
        return driver

    def test_preview_and_card_immediate_release_before_verified(self):
        driver = self.verified_driver()
        code, frames, events = self.run_menu(driver, [('send', req('partial', SECRET_TEXT)),
                                                      ('send', req('final', SECRET_TEXT)),
                                                      ('confirm', None)])
        self.assertEqual([f['state'] for f in frames], ['preview', 'confirm', 'verified'])
        self.assertEqual((code, len(driver.acts())), (0, 1))
        self.assertEqual(events[events.index(('written', 'verified')) - 1:],
                         [('released',), ('written', 'verified'), ('frame', 'verified')])

    def test_immediate_close_regression_repeated(self):
        for attempt in range(15):
            with self.subTest(attempt=attempt):
                driver = self.verified_driver()
                code, frames, _ = self.run_menu(driver, [('send', req('final', SECRET_TEXT)), ('confirm', None)])
                self.assertEqual(([f['state'] for f in frames], code), (['confirm', 'verified'], 0))
                self.assertEqual(len(driver.acts()), 1)

    def test_held_and_stopped_terminal_after_release(self):
        code, frames, _ = self.run_menu(FakeDriver(), [('send', req('final', '날씨 알려줘'))],
                                        classify=classify_by({}))
        self.assertEqual(frames[-1]['state'], 'held')
        driver = FakeDriver()
        code, frames, _ = self.run_menu(driver, [('send', req('final', SECRET_TEXT))])
        self.assertEqual([f['state'] for f in frames], ['confirm', 'stopped'])
        self.assertEqual(driver.acts(), [])

    def test_errors_and_exceptions_terminal_after_release(self):
        driver = FakeDriver()
        driver.scope_window = lambda t, w: {'type': 'error'}
        code, frames, _ = self.run_menu(driver, [('send', req('final', SECRET_TEXT))])
        self.assertEqual((code, frames[-1]['reason']), (2, 'window_scope_unavailable'))
        def boom(text, *, final=True):
            raise ValueError(SECRET_TEXT)
        with mock.patch('sys.stderr', io.StringIO()):
            code, frames, _ = self.run_menu(FakeDriver(), [('send', req('final', SECRET_TEXT))], classify=boom)
        self.assertEqual((code, frames[-1]['reason']), (1, 'internal_error'))
        code, frames, _ = self.run_menu(None, [('send', req('final', SECRET_TEXT))],
                                        preflight=lambda: {'verdict': 'session_locked'})
        self.assertEqual((code, frames[-1]['reason']), (1, 'session_locked'))

    def test_dispatch_exception_stays_unknown_after_release(self):
        driver = FakeDriver()
        with mock.patch.object(lr.LiveSession, '_readback', side_effect=RuntimeError(SECRET_TEXT)):
            code, frames, _ = self.run_menu(driver, [('send', req('final', SECRET_TEXT)), ('confirm', None)])
        self.assertEqual((code, frames[-1]['state'], frames[-1]['reason']), (1, 'unknown', 'dispatch_unknown'))
        self.assertEqual(len(driver.acts()), 1)

    def test_log_failure_never_changes_or_repeats_outcome(self):
        driver = self.verified_driver()
        code, frames, _ = self.run_menu(driver, [('send', req('final', SECRET_TEXT)), ('confirm', None)],
                                        log_raises=True)
        self.assertEqual(([f['state'] for f in frames], code), (['confirm', 'verified'], 0))
        self.assertEqual(len(driver.acts()), 1)

    def test_adapter_holds_first_terminal_only(self):
        pipes = Pipes(); self.addCleanup(pipes.close); pipes.write()
        channel = lr._TerminalLast(lr.LiveChannel(pipes.in_r, pipes.out_w, EPOCH))
        self.assertTrue(channel.send('preview', 'target_preview'))
        self.assertTrue(channel.send('verified', 'readback_verified'))
        self.assertFalse(channel.send('error', 'internal_error'))
        self.assertFalse(channel.send('bogus', 'not a reason'))   # any non-live state is terminal
        self.assertTrue(channel.flush())
        self.assertFalse(channel.flush())
        self.assertEqual([(r['state'], r['reason']) for r in pipes.replies()],
                         [('preview', 'target_preview'), ('verified', 'readback_verified')])


class RecordedOutcomeTests(unittest.TestCase):
    """Real classifier and selector, fake driver, through run_live: a hold or a
    stop is recorded as itself, never as done, and names only a fixed code."""
    argv = [SAFARI, '4242', '77']

    def setUp(self):
        from haejo.live_intent import classify
        from haejo.live_screen import select
        self.real = dict(classify=classify, select=select)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.flows = os.path.join(tmp.name, 'absent-flows')   # never the user's library

    def run_text(self, messages, *, driver=None, log=None, **kw):
        driver = FakeDriver(two_rows()) if driver is None else driver
        results = []

        class Log:
            def task_result(self, result):
                results.append(dict(result))
        pipes = Pipes(); self.addCleanup(pipes.close)
        pipes.write(*messages)
        with mock.patch.dict(os.environ, ENV):
            code = lr.run_live(self.argv, make_driver=lambda argv: driver, read_fd=pipes.in_r,
                               write_fd=pipes.out_w, preflight=lambda: {'verdict': 'ready'}, platform='darwin',
                               log=log or Log(), flow_directory=self.flows, **{**self.real, **kw})
        out = pipes.replies()
        if log is None:
            self.assertEqual(len(results), 1, results)
        return code, out, (results[0] if results else None), driver

    def assertNothingDone(self, out, driver):
        self.assertEqual(driver.acts(), [])
        self.assertFalse(any(r['state'] in ('confirm', 'verified', 'dispatched') or 'token' in r for r in out), out)

    # Actual typed finals and their speech-recognizer forms (spacing, punctuation,
    # politeness endings), plus general variations Live has no local kind for.
    REVIEW_FINALS = ('저장 버튼 눌러 줘', '이 페이지를 요약해 줘',
                     '저장 버튼 눌러줘', '저장 버튼 눌러 줘.', '저장 버튼 눌러 주세요', '저장버튼 눌러줘',
                     '이 페이지 요약해 줘', '이 페이지를 요약해줘.', '이 페이지를 요약해 주세요',
                     '날씨 알려줘', '이 메일에 답장해 줘', '화면 내용 정리해 줘')

    def test_general_instructions_go_to_agent_review(self):
        reviewed = []
        for text in self.REVIEW_FINALS:
            with self.subTest(text=text):
                intent = self.real['classify'](text, final=True)
                code, out, result, driver = self.run_text([req('final', text)])
                if (intent.kind, getattr(intent, 'reason', None)) != ('hold', 'unsupported'):
                    # A variation the classifier gives a local kind keeps that path: never review.
                    self.assertNotEqual(out[-1]['state'], 'review', (text, out))
                    self.assertNotEqual(result['status'], 'review', (text, result))
                    self.assertNothingDone(out, driver)
                    continue
                reviewed.append(text)
                # Exactly three keys: no label, kind, frame, token, target or result.
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
                # Waiting for the agent: neither done, failed, held nor sent; no error code.
                self.assertEqual(result, {'status': 'review', 'stage': 'live', 'target': SAFARI})
                self.assertEqual(code, 0)
                # Only run_live's own window scope and lease release: no screen read, no input.
                self.assertLessEqual(set(driver.names()), {'scope_window', 'release_targets'}, driver.calls)
                self.assertNothingDone(out, driver)
                self.assertNotIn(text, json.dumps([out, result], ensure_ascii=False))
        self.assertIn('저장 버튼 눌러 줘', reviewed)
        self.assertIn('이 페이지를 요약해 줘', reviewed)

    def test_actual_samples_are_classified_unsupported(self):
        # The two reported preview.10 finals must reach review, not a grammar exception.
        for text in ('저장 버튼 눌러 줘', '이 페이지를 요약해 줘'):
            with self.subTest(text=text):
                intent = self.real['classify'](text, final=True)
                self.assertEqual((intent.kind, intent.reason), ('hold', 'unsupported'))

    def test_review_after_partials_is_still_review_and_reads_nothing_more(self):
        # Partials may preview (a look); the final itself adds no look, card or input.
        text = '저장 버튼 눌러 줘'
        code, out, result, driver = self.run_text([req('partial', '저장'), req('partial', '저장 버튼'),
                                                   req('final', text)])
        looks = len(driver.observes())
        self.assertEqual(out[-1], {'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'})
        self.assertTrue(all(r['state'] == 'preview' for r in out[:-1]), out)
        self.assertEqual(result, {'status': 'review', 'stage': 'live', 'target': SAFARI})
        self.assertEqual(code, 0)
        self.assertNothingDone(out, driver)
        self.assertLessEqual(looks, 2)
        self.assertNotIn(text, json.dumps([out, result], ensure_ascii=False))

    def test_review_is_one_terminal_frame(self):
        # A second final after review is never read: one directive, one terminal frame.
        code, out, result, driver = self.run_text([req('final', '이 페이지를 요약해 줘'),
                                                   req('final', '저장 버튼 찾아 줘')])
        self.assertEqual(out, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
        self.assertEqual((driver.observes(), driver.acts()), ([], []))
        self.assertEqual(result, {'status': 'review', 'stage': 'live', 'target': SAFARI})

    def test_local_reads_and_safety_are_never_review(self):
        # A local locate miss keeps its held code; negations, stops and Flow misses keep theirs.
        cases = (('저장 버튼 찾아 줘', None), ('없는버튼 찾아 줘', 'held'), ('제출하지 마', 'held'),
                 ('저장 버튼 누르지 마', None), ('멈춰', 'stopped'), ('결제 플로우 실행해 줘', 'held'),
                 ('네', 'held'), ('여기', 'held'))
        for text, state in cases:
            with self.subTest(text=text):
                code, out, result, driver = self.run_text([req('final', text)])
                self.assertNotEqual(out[-1]['state'], 'review', out)
                self.assertNotEqual(result['status'], 'review', result)
                if state is not None:
                    self.assertEqual(out[-1]['state'], state, out)
                self.assertNothingDone(out, driver)

    def test_spoken_question_and_quote_receipts_say_review_and_no_words(self):
        for text in ('맨 위로 스크롤해 줘?', '“금액을 5만 원으로 바꿔 줘”', '두 번째 줄 제출 버튼 어디야', '이 링크 어디야'):
            with self.subTest(text=text):
                code, out, result, driver = self.run_text([req('final', text)])
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
                self.assertEqual(result, {'status': 'review', 'stage': 'live', 'target': SAFARI})
                self.assertEqual(code, 0)
                self.assertLessEqual(set(driver.names()), {'scope_window', 'release_targets'}, driver.calls)
                self.assertNothingDone(out, driver)
                self.assertNotIn(text, json.dumps([out, result], ensure_ascii=False))

    def test_saved_flow_question_or_quote_stays_a_flow_hold(self):
        # A Flow phrase is never handed on, even when its second look is a question or quoted.
        for text in ('월말 정산 플로우 실행해 줘?', "'월말 정산' 플로우 실행해 줘"):
            with self.subTest(text=text):
                with mock.patch('haejo.live_flow.live_names', return_value=['월말 정산']) as listed:
                    code, out, result, driver = self.run_text([req('final', text)])
                self.assertEqual(listed.call_count, 1)
                self.assertEqual(out[-1], {'epoch': EPOCH, 'state': 'held', 'reason': 'needs_clarification'})
                self.assertEqual(result['status'], 'held', result)
                self.assertEqual(driver.observes(), [])
                self.assertNothingDone(out, driver)

    def test_unknown_flow_after_lookup_is_held_as_unknown_flow(self):
        with mock.patch('haejo.live_flow.live_names', return_value=['경비 정산']) as listed:
            code, out, result, driver = self.run_text([req('final', '결제 플로우 실행해 줘')])
        self.assertEqual(listed.call_count, 1)                  # looked up first, then still unknown
        self.assertEqual((out[-1]['state'], out[-1]['reason']), ('held', 'unknown_flow'))
        self.assertEqual(result, {'status': 'held', 'stage': 'live', 'error': 'unknown_flow', 'target': SAFARI})
        self.assertEqual(driver.observes(), [])
        self.assertNothingDone(out, driver)

    def test_valid_locate_is_done_without_error(self):
        code, out, result, driver = self.run_text([req('final', '저장 버튼 찾아 줘')])
        self.assertEqual((out[-1]['state'], out[-1]['reason'], out[-1]['label']), ('located', 'target_located', '저장'))
        self.assertEqual(result, {'status': 'done', 'stage': 'live', 'target': SAFARI})
        self.assertEqual(code, 0)
        self.assertNothingDone(out, driver)

    def test_stop_is_recorded_stopped_without_error(self):
        for messages, reason in (([req('partial', '저장'), req('final', '멈춰')], 'user_stop'),
                                 ([req('final', '그만해 줘')], 'user_stop'),
                                 ([], 'input_closed')):
            with self.subTest(reason=reason, n=len(messages)):
                code, out, result, driver = self.run_text(messages)
                self.assertEqual((out[-1]['state'], out[-1]['reason']), ('stopped', reason))
                self.assertEqual(result, {'status': 'stopped', 'stage': 'live', 'target': SAFARI})
                self.assertEqual(code, 0)
                self.assertNothingDone(out, driver)

    def test_bare_agent_cancel_word_stops_without_review(self):
        # The agent panel's own cancel words, said alone: Live stops; no panel, nothing seen.
        for text in ('취소', '취소해', '취소해 줘', '취소해요', '취소해 주세요', ' 취소해 주세요. ', '취소!', '취소.'):
            with self.subTest(text=text):
                code, out, result, driver = self.run_text([req('final', text)])
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'stopped', 'reason': 'user_stop'}])
                self.assertEqual(result, {'status': 'stopped', 'stage': 'live', 'target': SAFARI})
                self.assertEqual(code, 0)
                self.assertEqual((driver.observes(), driver.acts()), ([], []))
                self.assertLessEqual(set(driver.names()), {'scope_window', 'release_targets'}, driver.calls)
                self.assertNothingDone(out, driver)
        # Undo, a question, quotes, a negation, a named button and other requests keep their paths.
        self.assertEqual(self.run_text([req('final', '실행 취소')])[1][-1]['reason'], 'undo_unsupported')
        for text in ('실행 취소', '취소?', '“취소”', '취소하지 마', '취소 버튼 눌러 줘', '예약 취소해 줘',
                     '이 페이지를 요약해 줘'):
            with self.subTest(kept=text):
                code, out, result, driver = self.run_text([req('final', text)])
                self.assertNotEqual(out[-1]['state'], 'stopped', out)
                self.assertNotEqual(result['status'], 'stopped', result)
                self.assertNothingDone(out, driver)

    def test_submit_guarded_general_request_stays_held_locally(self):
        # "제출하지 마" is never forwarded inside a request for the agent: a static local hold.
        for text in ('제출하지 마, 다른 탭 열어 줘', '제출하지 마 이 페이지를 요약해 줘'):
            with self.subTest(text=text):
                code, out, result, driver = self.run_text([req('final', text)])
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'needs_clarification'}])
                self.assertEqual(result, {'status': 'held', 'stage': 'live', 'error': 'needs_clarification',
                                          'target': SAFARI})
                self.assertEqual(code, 0)
                self.assertEqual((driver.observes(), driver.acts()), ([], []))
                self.assertNothingDone(out, driver)
                self.assertNotIn(text, json.dumps([out, result], ensure_ascii=False))

    def test_real_receipt_for_cancel_and_guarded_request_keeps_no_words(self):
        from haejo import activity
        for text, status, held_error in (('취소해 줘', 'stopped', None),
                                         ('제출하지 마, 다른 탭 열어 줘', 'held', 'needs_clarification')):
            with self.subTest(text=text):
                code, out, rows = self.real_log_rows(text, expected_held_error=held_error)
                self.assertEqual(out[-1]['state'], status, out)
                results = [r for r in rows if r.get('event') == 'task_result']
                self.assertEqual(len(results), 1, rows)
                self.assertEqual(results[0]['status'], status)
                self.assertFalse([r for r in rows if r.get('event') in ('access_start', 'access_end')], rows)
                payload = json.dumps(rows, ensure_ascii=False)
                for leaked in (text, '취소', '제출', '탭', EPOCH):
                    self.assertNotIn(leaked, payload)
                root = Path(self.tmp) / 'logs'
                paths = sorted(root.glob('*.jsonl'))
                self.assertEqual(len(paths), 1, paths)
                run = activity.parse_run(paths[0].stem, paths[0].read_bytes(), 0)
                self.assertEqual((run['command'], run['status']), ('live', status), run)
                for path in paths:
                    path.unlink()

    def test_safety_and_unclear_holds_keep_their_codes(self):
        cases = (('제출하지 마', 'negated'), ('이 액수 입력하지 마', 'negated'), ('아니요', 'negated'),
                 ('5000원', 'row_required'), ('2번 행 금액을 3000원으로 아니', 'incomplete_correction'),
                 ('금액을 오 만원으로', 'malformed_amount'), ('네', 'needs_clarification'),
                 ('여기', 'needs_clarification'), ('아래로 3번 스크롤해 줘', 'scroll_unit_required'),
                 ('위로 많이 스크롤해 줘', 'scroll_unit_required'))
        for text, reason in cases:
            with self.subTest(text=text):
                code, out, result, driver = self.run_text([req('final', text)])
                self.assertEqual((out[-1]['state'], out[-1]['reason']), ('held', reason))
                self.assertEqual(result, {'status': 'held', 'stage': 'live', 'error': reason, 'target': SAFARI})
                self.assertEqual(code, 0)
                self.assertNothingDone(out, driver)

    def test_submit_outside_the_fixture_stays_held(self):
        # Only the Safari fixture may submit; any other app holds before any look.
        self.argv = ['com.example.App', '4242', '77']
        code, out, result, driver = self.run_text([req('final', '1번 행 제출해줘')])
        self.assertEqual((out[-1]['state'], out[-1]['reason']), ('held', 'submit_not_supported'))
        self.assertEqual(result, {'status': 'held', 'stage': 'live', 'error': 'submit_not_supported',
                                  'target': 'com.example.App'})
        self.assertEqual(driver.observes(), [])
        self.assertNothingDone(out, driver)

    def test_unlisted_held_reason_never_reaches_the_record(self):
        listed = sorted(lr.LIVE_HELD_ERRORS)
        for reason, expected in ([(r, r) for r in listed] +
                                 [(raw, lr.HELD_LOG_FALLBACK) for raw in (
                                     'secret_code', 'helper_said_this', 'target_not_found ', 'Negated', '',
                                     SECRET_TEXT, 'x' * 70, None, 7, type('S', (str,), {})('negated'))]):
            with self.subTest(reason=repr(reason)[:40]):
                self.assertEqual(lr.held_log_error(reason), expected)
                with mock.patch.object(lr.LiveSession, 'run', return_value=('held', reason)):
                    code, out, result, driver = self.run_text([])
                self.assertEqual(result, {'status': 'held', 'stage': 'live', 'error': expected, 'target': SAFARI})
                self.assertEqual(code, 0)
        self.assertNotIn(lr.HELD_LOG_FALLBACK, listed)
        for code_ in listed + [lr.HELD_LOG_FALLBACK]:
            self.assertRegex(code_, r'^[a-z][a-z0-9_]{0,63}$')

    def test_stopped_never_records_its_reason(self):
        for reason in ('user_stop', 'superseded', 'secret_code', SECRET_TEXT):
            with self.subTest(reason=reason[:20]):
                with mock.patch.object(lr.LiveSession, 'run', return_value=('stopped', reason)):
                    code, out, result, driver = self.run_text([])
                self.assertEqual(result, {'status': 'stopped', 'stage': 'live', 'target': SAFARI})
                self.assertEqual(code, 0)

    def test_failures_unchanged(self):
        with mock.patch.object(lr.LiveSession, 'run', return_value=('error', 'token_invalid')):
            code, out, result, _ = self.run_text([])
        self.assertEqual((code, result), (1, {'status': 'failed', 'stage': 'live', 'error': 'token_invalid',
                                              'target': SAFARI}))

    def real_log_rows(self, text, expected_held_error=None):
        from haejo.access_log import AccessLog
        root = Path(self.tmp) / 'logs'
        log = AccessLog('live', root=root)
        try:
            code, out, _, driver = self.run_text([req('final', text)], log=log)
            if expected_held_error is None:
                self.assertFalse(log.failure_recorded)
            else:
                # A held result carries its static code, which AccessLog records as the last failure.
                self.assertTrue(log.failure_recorded)
                self.assertEqual(log.last_failure, {'error': expected_held_error, 'stage': 'live'})
        finally:
            log.finish(0); log.close()
        return code, out, [json.loads(line) for p in root.glob('*.jsonl') for line in p.read_text().splitlines()]

    def test_real_access_log_receipt_says_review_and_no_words(self):
        from haejo import activity
        for text in ('저장 버튼 눌러 줘', '이 페이지를 요약해 줘'):
            with self.subTest(text=text):
                code, out, rows = self.real_log_rows(text)
                results = [r for r in rows if r.get('event') == 'task_result']
                self.assertEqual(len(results), 1, rows)
                self.assertEqual(results[0]['status'], 'review')
                self.assertNotIn('error', results[0])
                # No helper access was recorded: nothing local ran for it.
                self.assertFalse([r for r in rows if r.get('event') in ('access_start', 'access_end')], rows)
                payload = json.dumps(rows, ensure_ascii=False)
                for leaked in (text, '저장', '버튼', '페이지', '요약', EPOCH):
                    self.assertNotIn(leaked, payload)
                # The activity report shows it as waiting for review: not completed, failed or held.
                root = Path(self.tmp) / 'logs'
                paths = sorted(root.glob('*.jsonl'))
                self.assertEqual(len(paths), 1, paths)
                run = activity.parse_run(paths[0].stem, paths[0].read_bytes(), 0)
                self.assertEqual((run['command'], run['status'], run['error']), ('live', 'review', ''), run)
                for path in paths:
                    path.unlink()

    def test_bare_scroll_direction_is_review_in_status_and_activity(self):
        from haejo import activity
        for text in ('아래로 스크롤해 줘', '위로 스크롤해 주세요', 'scroll down', 'scroll up'):
            with self.subTest(text=text):
                code, out, result, driver = self.run_text([req('final', text)])
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
                self.assertEqual(result, {'status': 'review', 'stage': 'live', 'target': SAFARI})
                self.assertEqual(code, 0)
                self.assertEqual((driver.observes(), driver.acts()), ([], []))
                self.assertLessEqual(set(driver.names()), {'scope_window', 'release_targets'}, driver.calls)
                self.assertNothingDone(out, driver)
                self.assertNotIn(text, json.dumps([out, result], ensure_ascii=False))
                code, out, rows = self.real_log_rows(text)
                results = [r for r in rows if r.get('event') == 'task_result']
                self.assertEqual(len(results), 1, rows)
                self.assertEqual(results[0]['status'], 'review')
                self.assertNotIn('error', results[0])
                self.assertFalse([r for r in rows if r.get('event') in ('access_start', 'access_end')], rows)
                payload = json.dumps(rows, ensure_ascii=False)
                for leaked in (text, '스크롤', 'scroll_unit_required', EPOCH):
                    self.assertNotIn(leaked, payload)
                root = Path(self.tmp) / 'logs'
                paths = sorted(root.glob('*.jsonl'))
                self.assertEqual(len(paths), 1, paths)
                run = activity.parse_run(paths[0].stem, paths[0].read_bytes(), 0)
                self.assertEqual((run['command'], run['status'], run['error']), ('live', 'review', ''), run)
                for path in paths:
                    path.unlink()
        # A scroll with a count still holds with its own static code in the record.
        code, out, result, driver = self.run_text([req('final', '아래로 3번 스크롤해 줘')])
        self.assertEqual((out[-1]['state'], out[-1]['reason']), ('held', 'scroll_unit_required'))
        self.assertEqual(result, {'status': 'held', 'stage': 'live', 'error': 'scroll_unit_required', 'target': SAFARI})
        self.assertNothingDone(out, driver)


class AccessLogTests(unittest.TestCase):
    def test_access_log_holds_no_user_content(self):
        from datetime import datetime as real_datetime
        from haejo import access_log
        from haejo.access_log import AccessLog, AccessLoggingDriver, current

        class Clock(real_datetime):
            """Every receipt time ends in …291200: the digits that once made this flaky."""
            @classmethod
            def now(cls, tz=None):
                return real_datetime(2026, 12, 16, 8, 43, 59, 291200, tzinfo=tz)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(access_log, 'datetime', Clock):
            root = Path(tmp) / 'logs'
            with mock.patch.object(access_log.os, 'getpid', return_value=1200):
                log = AccessLog('live', root=root)
            driver = FakeDriver()
            driver.after_act = lambda d, a: d.items[0].update(value=a['value'], binding=binding(500))
            wrapped = AccessLoggingDriver(driver, log)
            pipes = Pipes(); self.addCleanup(pipes.close)
            pipes.write(req('final', SECRET_TEXT), close=False)
            channel = lr.LiveChannel(pipes.in_r, pipes.out_w, EPOCH)
            s = lr.LiveSession(ARGS, wrapped, channel, classify=classify_by(AMOUNT), select=select_by_identifier,
                               flow_directory=os.path.join(tmp, 'absent-flows'))
            token = current.set(log)
            try:
                s._handle(channel.receive(s.deadline))
                s._handle(req('confirm', s.card.token))
                lr._record(log, 'done', None, ARGS.bundle, stage='dispatch')
            finally:
                current.reset(token)
                log.finish(0); log.close()
            self.assertEqual(pipes.replies()[-1]['state'], 'verified')
            text = ''.join(p.read_text() for p in root.glob('*.jsonl'))
            self.assertIn('291200', text)          # the raw receipt really carries those digits
            self.assertIn('"pid":1200', text)
            # Only the receipt's own clock/pid/elapsed values are set aside; all else is checked.
            payload = receipt_payload(text)
            self.assertIn('"action":"set_value"', payload)
            self.assertIn('"event":"access_start"', payload)
            for leaked in (SECRET_TEXT, '비밀메모', '5000', '1200', '금액', '교통비', '제출', 'haejo-live-trip',
                           EPOCH, binding(2), binding(500), 'o2'):
                self.assertNotIn(leaked, payload)


class ReceiptPayloadTests(unittest.TestCase):
    """The shared log check masks machine metadata only, never a leak."""

    AT = '2026-12-16T08:43:59.291200+00:00'

    def row(self, **extra):
        return json.dumps({'schema': 1, 'sequence': 3, 'event': 'access_end', 'at': self.AT,
                           'elapsed_ms': 5000, 'pid': 1200, 'operation': 'act', **extra}, ensure_ascii=False)

    def test_clock_pid_and_elapsed_digits_do_not_count_as_leaks(self):
        payload = receipt_payload(self.row() + '\n' + self.row(event='command_end'))
        for digits in ('1200', '5000', '291200', '2026'):
            self.assertNotIn(digits, payload)
        rows = [json.loads(line) for line in payload.splitlines()]
        self.assertEqual([(r['at'], r['pid'], r['elapsed_ms']) for r in rows], [(None, None, None)] * 2)
        self.assertEqual(rows[0]['operation'], 'act')

    def test_identical_values_as_payload_are_still_caught(self):
        leaks = [({'value': 1200}, '1200'), ({'detail': '5000'}, '5000'), ({'amount': 1200.0}, '1200'),
                 ({'detail': {'pid': 1200}}, '1200'), ({'detail': {'elapsed_ms': 5000}}, '5000'),
                 ({'detail': {'at': self.AT}}, '291200'), ({'items': [5000]}, '5000'),
                 ({'started_at': self.AT}, '291200'), ({'1200': True}, '1200'),
                 ({'text': SECRET_TEXT}, '비밀메모'), ({'reference': 'd' * 64}, 'd' * 64)]
        for extra, needle in leaks:
            with self.subTest(extra=sorted(extra)):
                self.assertIn(needle, receipt_payload(self.row(**extra)))

    def test_metadata_must_really_be_metadata(self):
        bad = [{'at': '1200'}, {'at': self.AT + ' 5000'}, {'at': '2026-12-16T08:43:59'}, {'at': 1200},
               {'pid': '1200'}, {'pid': True}, {'pid': 0}, {'pid': 1200.0},
               {'elapsed_ms': '5000'}, {'elapsed_ms': True}, {'elapsed_ms': -1}]
        for extra in bad:
            with self.subTest(extra=extra):
                with self.assertRaises(ValueError) as caught:
                    receipt_payload(self.row(**extra))
                self.assertNotIn('1200', str(caught.exception))
                self.assertNotIn('5000', str(caught.exception))

    def test_malformed_lines_refused(self):
        for raw in ('not json', '[1200]', '{"pid": 1200, "pid": 7}', '{"elapsed_ms": NaN}', '"5000"'):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    receipt_payload(raw)
        self.assertEqual(receipt_payload('\n\n'), '')


class HelperHookTests(unittest.TestCase):
    def driver(self):
        from haejo.helper import HelperDriver
        d = HelperDriver.__new__(HelperDriver)
        d.capabilities = set()
        d.sent = []
        d._send = lambda msg: d.sent.append(msg) or {'type': 'acted'}
        return d

    def test_live_binding_travels_only_on_the_two_shapes(self):
        d = self.driver()
        good = [{'name': 'set_value', 'element_index': 3, 'value': '5000'}, {'name': 'click', 'element_index': 4}]
        for action in good:
            self.assertEqual(d.act('o1', 'com.example.App', action, risk_class='confirm', approved=True,
                                   live_binding=binding(1))['type'], 'acted')
        self.assertEqual([m['live_binding'] for m in d.sent], [binding(1)] * 2)
        self.assertNotIn('submit_authorized', d.sent[1])
        bad_actions = [{'name': 'set_value', 'element_index': 3, 'value': '05'},
                       {'name': 'set_value', 'element_index': 3, 'value': '１'},
                       {'name': 'set_value', 'element_index': 3, 'value': '1' * 13},
                       {'name': 'set_value', 'element_index': 3, 'value': 5},
                       {'name': 'click', 'element_index': 3, 'route': 'pointer'},
                       {'name': 'click', 'element_index': True},
                       {'name': 'press_key', 'key': 'Return'},
                       {'name': 'click_point', 'element_index': 1}]
        for action in bad_actions:
            with self.subTest(action=action):
                self.assertEqual(d.act('o1', 'x.y', action, risk_class='confirm', approved=True,
                                       live_binding=binding(1))['error'], 'live_action_invalid')
        for kwargs in ({'risk_class': 'none', 'approved': True}, {'risk_class': 'confirm', 'approved': False},
                       {'risk_class': 'confirm', 'approved': True, 'submit_authorized': True},
                       {'risk_class': 'confirm', 'approved': True, 'expect': {'role': 'AXButton'}},
                       {'risk_class': 'confirm', 'approved': True, 'live_binding': 'A' * 64}):
            with self.subTest(kwargs=kwargs):
                args = dict(kwargs)
                args.setdefault('live_binding', binding(1))
                self.assertEqual(d.act('o1', 'x.y', good[1], **args)['error'], 'live_action_invalid')
        self.assertEqual(len(d.sent), 2)

    def test_ordinary_act_unchanged(self):
        d = self.driver()
        d.act('o1', 'x.y', {'name': 'set_value', 'element_index': 1, 'value': 'abc'})
        self.assertNotIn('live_binding', d.sent[0])

    def test_live_observe_never_unhides(self):
        from haejo import helper
        d = self.driver()
        d._last_action_at = 0.0
        d._send = lambda msg: {'type': 'error', 'error': 'no_window_content', 'reason': 'app_hidden'}
        with mock.patch.object(helper, '_unhide_target', side_effect=AssertionError('unhid')):
            self.assertEqual(d.observe('x.y', unhide=False)['reason'], 'app_hidden')
        self.assertEqual(d.observe('x.y', unhide='no')['error'], 'invalid_observe_request')

    def test_release_targets_message_is_bare_and_clears_scope(self):
        d = self.driver()
        d.capabilities = {'session.release_targets', 'session.window_scope'}
        d._send = lambda msg: d.sent.append(msg) or {'type': 'targets_released', 'observation_invalidated': True}
        self.assertEqual(d.scope_window('x.y', 7)['type'], 'window_scope')
        d.release_targets()
        self.assertEqual(d.sent, [{'type': 'release_targets'}])
        self.assertEqual(d.scope_window('x.y', 7)['type'], 'window_scope')   # re-pin allowed after release


class CliRouteTests(unittest.TestCase):
    def test_live_bypasses_task_binding_and_other_commands(self):
        from haejo import cli
        with mock.patch('haejo.live_runtime.cli_main', return_value=0) as live, \
                mock.patch.object(cli, '_task_binding', side_effect=AssertionError('task')):
            self.assertEqual(cli.main(['live', 'a.b', '1', '2']), 0)
        live.assert_called_once_with(['a.b', '1', '2'])

    def test_cli_main_without_launcher_refuses(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {'HAEJO_LIVE_EPOCH': '', 'HAEJO_HELPER_FD': ''}), \
                mock.patch('haejo.access_log.log_directory', return_value=Path(tmp) / 'logs'):
            self.assertEqual(lr.cli_main(['a.b', '1', '2']), 2)


if __name__ == '__main__':
    unittest.main()
