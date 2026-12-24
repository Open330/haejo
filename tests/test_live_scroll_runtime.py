"""Haejo Live vertical scroll: wire contract, runtime card lifecycle and driver guards.

Python only, with injected fakes: no helper, launcher, app, screen or AX. The
classifier is injected (the scroll grammar lands separately in live_intent).
"""
import json
import os
import unittest
from dataclasses import dataclass

from haejo import live_runtime as lr
from haejo import live_scroll as ls

try:
    from tests.test_live_runtime import ARGS, EPOCH, SAFARI, Pipes, req, binding
except ImportError:
    from test_live_runtime import ARGS, EPOCH, SAFARI, Pipes, req, binding

CAPS = {'live.v1', 'session.window_scope', 'session.release_targets', ls.HELPER_CAPABILITY}
LAUNCHER = frozenset({'live_launcher_v1', ls.LAUNCHER_CAPABILITY})
BIND = binding(0x5c)
TEXT = '아래로 조금 스크롤해 줘'


@dataclass(frozen=True)
class ScrollIntent:
    kind: str = 'scroll'
    scroll: str = 'down'
    query: str = ''
    row: int | None = None
    amount: int | None = None
    corrected: bool = False
    reason: str = ''
    relative: bool = False
    submit_forbidden: bool = False


def ready(position=420, *, index=17, frame=(0, 77, 1280, 823), bind=BIND):
    return {'status': 'ready', 'index': index, 'frame': list(frame), 'position': position, 'binding': bind}


def scroll_reply(block, *, window=(0, 25, 1280, 875), obs='o1', **extra):
    live = {'epoch': EPOCH, 'pid': ARGS.pid, 'window_id': ARGS.window_id, 'window_frame': list(window),
            'complete': False, 'items': [], 'scroll': block}
    live.update(extra)
    return {'type': 'observation', 'obs_id': obs, 'target': SAFARI, 'live': live}


def verified_reply(obs):
    return {'type': 'acted', 'action': 'scroll_vertical', 'obs_id': obs, 'unverified': False,
            'live': {'epoch': EPOCH, 'outcome': 'verified', 'kind': 'scroll'}}


class ScrollDriver:
    """Serves dedicated scroll looks from a list (the last one repeats)."""

    def __init__(self, blocks=None, *, caps=CAPS, launcher=LAUNCHER, act_reply=None, act_raises=False):
        self.blocks = list(blocks or [ready()])
        self.capabilities, self.launcher_capabilities = set(caps), frozenset(launcher)
        self.act_reply, self.act_raises = act_reply, act_raises
        self.calls = []
        self.window = (0, 25, 1280, 875)

    def observe(self, target, **kwargs):
        self.calls.append(('observe', target, kwargs))
        n = len(self.observes())
        block = self.blocks[min(n - 1, len(self.blocks) - 1)]
        if kwargs.get('_live_scroll') is not True:
            raise AssertionError('a scroll directive looked without the scroll flag')
        return scroll_reply(json.loads(json.dumps(block)), window=self.window, obs=f'o{n}')

    def act(self, obs_id, target, action, **kwargs):
        self.calls.append(('act', obs_id, target, action, kwargs))
        if self.act_raises:
            raise RuntimeError('peer text')
        return verified_reply(obs_id) if self.act_reply is None else self.act_reply

    def scope_window(self, target, window_id):
        self.calls.append(('scope_window', target, window_id))
        return {'type': 'window_scope', 'window_id': window_id}

    def release_targets(self):
        self.calls.append(('release_targets',))
        return {'type': 'targets_released', 'observation_invalidated': True}

    def observes(self):
        return [c for c in self.calls if c[0] == 'observe']

    def acts(self):
        return [c for c in self.calls if c[0] == 'act']


# ---------------------------------------------------------------- pure contract
class PureContractTests(unittest.TestCase):
    def test_targets_are_fixed_thousandths(self):
        cases = [('top', 420, 0), ('bottom', 420, 1000), ('up', 420, 320), ('down', 420, 520),
                 ('up', 50, 0), ('down', 950, 1000), ('up', 0, 0), ('down', 1000, 1000)]
        for direction, start, to in cases:
            with self.subTest(direction=direction, start=start):
                self.assertEqual(ls.target(direction, start), to)
        for bad in [('page', 1), ('down', -1), ('down', 1001), ('down', True), ('down', 4.0), ('DOWN', 1)]:
            self.assertIsNone(ls.target(*bad))

    def test_legal_move_is_exact_and_never_a_noop(self):
        self.assertTrue(ls.legal_move('down', 420, 520))
        self.assertTrue(ls.legal_move('top', 420, 0))
        for args in [('down', 420, 521), ('down', 420, 420), ('up', 0, 0), ('top', 0, 0), ('bottom', 1000, 1000),
                     ('down', 420, True), ('down', 420, 520.0), ('up', 420, 520), ('down', 950, 1050)]:
            with self.subTest(args=args):
                self.assertFalse(ls.legal_move(*args))

    def test_block_shape_is_strict(self):
        self.assertEqual(ls.parse_block(ready()), ready())
        for status in sorted(ls.STATUSES - {'ready'}):
            self.assertEqual(ls.parse_block({'status': status}), {'status': status})
        bad = [None, [], {}, {'status': 'READY'}, {'status': ['ready']}, {'status': 'none', 'index': 1},
               {**ready(), 'label': 'x'}, {**ready(), 'value': '1'}, {k: v for k, v in ready().items() if k != 'binding'},
               ready(index=True), ready(index=100_000), ready(index=-1), ready(position=1001), ready(position=True),
               {**ready(), 'position': 420.0}, ready(frame=(0, 0, 0, 10)), ready(frame=(0.5, 0, 10, 10)),
               ready(frame=(0, 0, 10, True)), ready(bind='A' * 64), ready(bind='a' * 63), ready(bind='ａ' * 64),
               {**ready(), 'frame': [0, 0, 10]}, {'status': 'pending'}]
        for block in bad:
            with self.subTest(block=block):
                self.assertIsNone(ls.parse_block(block))

    def test_refusal_codes(self):
        self.assertEqual(ls.refusal('incomplete'), 'scroll_incomplete')
        self.assertEqual(ls.refusal('not_front'), 'scroll_area_not_front')
        self.assertEqual(ls.end_reason('up'), 'already_at_top')
        self.assertEqual(ls.end_reason('bottom'), 'already_at_bottom')

    def test_action_shape(self):
        good = {'name': 'scroll_vertical', 'element_index': 17, 'to': 520}
        self.assertIsNone(ls.action_problem(good))
        self.assertIsNone(lr.live_action_problem(good, BIND))
        bad = [{**good, 'value': '520'}, {**good, 'direction': 'down'}, {**good, 'to': 1001}, {**good, 'to': -1},
               {**good, 'to': True}, {**good, 'to': 520.0}, {**good, 'to': '520'}, {**good, 'element_index': 100_000},
               {**good, 'element_index': False}, {'name': 'scroll_vertical', 'element_index': 17},
               {'name': 'scroll', 'element_index': 17, 'direction': 'down'}]
        for action in bad:
            with self.subTest(action=action):
                self.assertIsNotNone(lr.live_action_problem(action, BIND))
        self.assertEqual(lr.live_action_problem(good, 'A' * 64), 'binding')

    def test_capability_needs_both_exact_names(self):
        class D:
            pass
        d = D()
        old = CAPS - {ls.HELPER_CAPABILITY}
        for helper, launcher, ok in [(CAPS, LAUNCHER, True), (old, LAUNCHER, False),
                                     (CAPS, frozenset({'live_launcher_v1'}), False),
                                     (old | {'live.scroll'}, frozenset({'live_scroll'}), False),
                                     (old | {'live.scroll_v0'}, frozenset({'live_scroll_v0'}), False),
                                     (old | {ls.LAUNCHER_CAPABILITY}, frozenset({ls.HELPER_CAPABILITY}), False)]:
            d.capabilities, d.launcher_capabilities = set(helper), frozenset(launcher)
            with self.subTest(helper=sorted(helper), launcher=sorted(launcher)):
                self.assertEqual(ls.supported(d), ok)
        d.capabilities, d.launcher_capabilities = list(CAPS), list(LAUNCHER)
        self.assertFalse(ls.supported(d))      # only the driver's own parsed sets count
        self.assertFalse(ls.supported(object()))


# ---------------------------------------------------------------- snapshot
class SnapshotTests(unittest.TestCase):
    def test_dedicated_look_is_exact(self):
        obs, live, problem = lr.live_snapshot(scroll_reply(ready()), ARGS, scroll=True)
        self.assertIsNone(problem)
        self.assertEqual((obs, live['scroll'], live['complete'], live['items']), ('o1', ready(), False, []))

    def test_dedicated_look_refuses_anything_more(self):
        good = scroll_reply(ready())['live']
        variants = [dict(good, complete=True), dict(good, items=[{'index': 1}]), dict(good, pointer=[1.0, 2.0]),
                    dict(good, extra=1), dict(good, window_frame=[0.0, 25, 1280, 875]), dict(good, scroll=None),
                    {k: v for k, v in good.items() if k != 'scroll'}, dict(good, complete=0),
                    dict(good, scroll={**ready(), 'label': '식비'})]
        for live in variants:
            with self.subTest(keys=sorted(live)):
                reply = {'type': 'observation', 'obs_id': 'o1', 'live': live}
                self.assertEqual(lr.live_snapshot(reply, ARGS, scroll=True)[2], 'snapshot_malformed')
        wrong_epoch = scroll_reply(ready())
        wrong_epoch['live']['epoch'] = 'b' * 32
        self.assertEqual(lr.live_snapshot(wrong_epoch, ARGS, scroll=True)[2], 'target_changed')

    def test_item_snapshot_never_carries_a_scroll_block(self):
        reply = {'type': 'observation', 'obs_id': 'o1',
                 'live': {'epoch': EPOCH, 'pid': ARGS.pid, 'window_id': ARGS.window_id,
                          'window_frame': [0, 0, 800, 600], 'complete': True, 'items': [], 'scroll': ready()}}
        self.assertEqual(lr.live_snapshot(reply, ARGS)[2], 'snapshot_malformed')
        del reply['live']['scroll']
        self.assertIsNone(lr.live_snapshot(reply, ARGS)[2])


# ---------------------------------------------------------------- menu frames
class ReplyTests(unittest.TestCase):
    CARD = dict(kind='scroll', token='c' * 32, direction='down', scroll_from=420, scroll_to=520,
                window_frame=[0, 25, 1280, 875], target_frame=[0, 77, 1280, 823])

    def test_card_has_exactly_its_keys(self):
        reply = lr.make_reply(EPOCH, 'confirm', 'awaiting_scroll_confirmation', label='x', amount=5, row=2,
                              previous=1, number=3, reference=binding(1), **self.CARD)
        self.assertEqual(set(reply), {'epoch', 'state', 'reason', 'kind', 'token', 'direction', 'scroll_from',
                                      'scroll_to', 'window_frame', 'target_frame'})
        self.assertEqual(reply['target_frame'], [0, 77, 1280, 823])

    def test_verified_and_others(self):
        verified = lr.make_reply(EPOCH, 'verified', 'scroll_matched', **self.CARD)
        self.assertEqual(verified, {'epoch': EPOCH, 'state': 'verified', 'reason': 'scroll_matched', 'kind': 'scroll',
                                    'direction': 'down', 'scroll_from': 420, 'scroll_to': 520})
        for state, reason in [('unknown', 'dispatch_unknown'), ('held', 'already_at_top'), ('error', 'target_changed'),
                              ('stopped', 'superseded')]:
            with self.subTest(state=state):
                self.assertEqual(lr.make_reply(EPOCH, state, reason, label='x', amount=1, **self.CARD),
                                 {'epoch': EPOCH, 'state': state, 'reason': reason, 'kind': 'scroll'})

    def test_illegal_moves_and_frames_are_never_shown(self):
        for change in [dict(scroll_to=521), dict(scroll_from=520), dict(direction='page'), dict(scroll_to=True),
                       dict(token='C' * 32), dict(target_frame=[0.5, 77, 1280, 823]), dict(window_frame=None)]:
            with self.subTest(change=change):
                card = lr.make_reply(EPOCH, 'confirm', 'awaiting_scroll_confirmation', **{**self.CARD, **change})
                self.assertEqual(card, {'epoch': EPOCH, 'state': 'error', 'reason': 'internal_error', 'kind': 'scroll'})
        bad = lr.make_reply(EPOCH, 'verified', 'scroll_matched', **{**self.CARD, 'scroll_to': 0})
        self.assertEqual(bad, {'epoch': EPOCH, 'state': 'unknown', 'reason': 'dispatch_unknown', 'kind': 'scroll'})

    def test_other_kinds_never_carry_scroll_fields(self):
        for kind in ('set_amount', 'submit', 'flow', 'locate', None):
            with self.subTest(kind=kind):
                fields = dict(self.CARD, kind=kind, amount=5000, label='식비 금액')
                reply = lr.make_reply(EPOCH, 'confirm', 'awaiting_confirmation', **fields)
                self.assertFalse({'direction', 'scroll_from', 'scroll_to'} & set(reply))


# ---------------------------------------------------------------- session
class ScrollSessionTests(unittest.TestCase):
    def setUp(self):
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)

    def session(self, driver, intent=None, **kw):
        intent = ScrollIntent() if intent is None else intent
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)

        def classify(text, *, final=True, flows=()):
            return intent if final else ScrollIntent(kind='hold', scroll='', reason='partial')

        def select(*a, **k):
            raise AssertionError('a scroll never selects an item')
        return lr.LiveSession(ARGS, driver, channel, classify=classify, select=select, **kw)

    def final(self, driver, intent=None, **kw):
        s = self.session(driver, intent, **kw)
        done = s._handle(req('final', TEXT))
        return s, done

    def fresh_replies(self, s):
        replies = self.pipes.replies()
        self.pipes.out_r, s.channel.write_fd = os.pipe()
        self.pipes.out_w = s.channel.write_fd
        return replies

    def offer(self, driver, intent=None, **kw):
        s, done = self.final(driver, intent, **kw)
        self.assertFalse(done)
        card = self.fresh_replies(s)[-1]
        self.assertEqual(card['state'], 'confirm', card)
        return s, card

    def test_card_then_one_bound_act_then_verified(self):
        driver = ScrollDriver()
        s, card = self.offer(driver)
        self.assertEqual(card, {'epoch': EPOCH, 'state': 'confirm', 'reason': 'awaiting_scroll_confirmation',
                                'kind': 'scroll', 'token': card['token'], 'direction': 'down', 'scroll_from': 420,
                                'scroll_to': 520, 'window_frame': [0, 25, 1280, 875],
                                'target_frame': [0, 77, 1280, 823]})
        self.assertEqual(driver.observes()[0][2], {'unhide': False, '_live_scroll': True})
        self.assertIn(('release_targets',), driver.calls)      # the lease is yielded while the card is up
        self.assertTrue(s._handle(req('confirm', card['token'])))
        [result] = self.pipes.replies()
        self.assertEqual(result, {'epoch': EPOCH, 'state': 'verified', 'reason': 'scroll_matched', 'kind': 'scroll',
                                  'direction': 'down', 'scroll_from': 420, 'scroll_to': 520})
        [act] = driver.acts()
        self.assertEqual(act[1:4], ('o2', SAFARI, {'name': 'scroll_vertical', 'element_index': 17, 'to': 520}))
        self.assertEqual(act[4], {'risk_class': 'confirm', 'intent_text': '', 'approved': True, 'live_binding': BIND})
        names = [c[0] for c in driver.calls]
        self.assertEqual(names, ['observe', 'release_targets', 'scope_window', 'observe', 'act'])   # no readback look
        self.assertTrue(s.dispatched)

    def test_each_direction(self):
        for direction, start, to in [('top', 420, 0), ('bottom', 420, 1000), ('up', 50, 0), ('down', 950, 1000)]:
            with self.subTest(direction=direction):
                driver = ScrollDriver([ready(start)])
                s, card = self.offer(driver, ScrollIntent(scroll=direction))
                self.assertEqual((card['direction'], card['scroll_from'], card['scroll_to']), (direction, start, to))
                s._handle(req('confirm', card['token']))
                self.assertEqual(driver.acts()[0][3]['to'], to)
                self.pipes.replies()
                self.pipes.out_r, self.pipes.out_w = os.pipe()

    def test_noop_ends_without_card_or_input(self):
        for direction, start, reason in [('top', 0, 'already_at_top'), ('up', 0, 'already_at_top'),
                                         ('bottom', 1000, 'already_at_bottom'), ('down', 1000, 'already_at_bottom')]:
            with self.subTest(direction=direction):
                driver = ScrollDriver([ready(start)])
                s, done = self.final(driver, ScrollIntent(scroll=direction))
                self.assertTrue(done)
                self.assertEqual(self.fresh_replies(s)[-1],
                                 {'epoch': EPOCH, 'state': 'held', 'reason': reason, 'kind': 'scroll'})
                self.assertEqual(driver.acts(), [])
                self.assertNotIn(('release_targets',), driver.calls)

    def test_area_refusals(self):
        for status in sorted(ls.STATUSES - {'ready'}):
            with self.subTest(status=status):
                driver = ScrollDriver([{'status': status}])
                s, done = self.final(driver)
                self.assertTrue(done)
                self.assertEqual(self.fresh_replies(s)[-1],
                                 {'epoch': EPOCH, 'state': 'held', 'reason': ls.refusal(status), 'kind': 'scroll'})
                self.assertEqual(driver.acts(), [])

    def test_unsupported_never_looks(self):
        for caps, launcher in [(CAPS - {ls.HELPER_CAPABILITY}, LAUNCHER), (CAPS, frozenset({'live_launcher_v1'})),
                               (set(), frozenset())]:
            with self.subTest(caps=sorted(caps), launcher=sorted(launcher)):
                driver = ScrollDriver(caps=caps, launcher=launcher)
                s, done = self.final(driver)
                self.assertTrue(done)
                self.assertEqual(self.fresh_replies(s)[-1]['reason'], 'scroll_not_supported')
                self.assertEqual(driver.calls, [])

    def test_bad_direction_holds(self):
        for direction in ('page', '', None, ['down'], 'DOWN'):
            with self.subTest(direction=direction):
                driver = ScrollDriver()
                s, done = self.final(driver, ScrollIntent(scroll=direction))
                self.assertTrue(done)
                self.assertEqual(self.fresh_replies(s)[-1],
                                 {'epoch': EPOCH, 'state': 'held', 'reason': 'needs_clarification', 'kind': 'scroll'})
                self.assertEqual(driver.calls, [])

    def test_malformed_look_is_an_error(self):
        driver = ScrollDriver([{**ready(), 'label': '메일 제목'}])
        s, done = self.final(driver)
        self.assertTrue(done)
        self.assertEqual(self.fresh_replies(s)[-1], {'epoch': EPOCH, 'state': 'error', 'reason': 'snapshot_malformed'})

    def test_any_change_before_the_act_stops_it(self):
        changes = [ready(430), ready(bind=binding(0x5d)), ready(index=18), ready(frame=(0, 78, 1280, 823)),
                   {'status': 'covered'}, {'status': 'not_front'}, {'status': 'incomplete'}]
        for fresh in changes:
            with self.subTest(fresh=fresh):
                driver = ScrollDriver([ready(), fresh])
                s, card = self.offer(driver)
                self.assertTrue(s._handle(req('confirm', card['token'])))
                self.assertEqual(self.fresh_replies(s)[-1], {'epoch': EPOCH, 'state': 'error', 'reason': 'target_changed'})
                self.assertEqual(driver.acts(), [])
                self.assertFalse(s.dispatched)

    def test_moved_window_stops_it(self):
        driver = ScrollDriver()
        s, card = self.offer(driver)
        driver.window = (0, 30, 1280, 875)
        s._handle(req('confirm', card['token']))
        self.assertEqual(self.fresh_replies(s)[-1]['reason'], 'target_changed')
        self.assertEqual(driver.acts(), [])

    def test_outcomes_never_claim_more_than_the_receipt(self):
        dispatched = {'type': 'acted', 'action': 'scroll_vertical', 'obs_id': 'o2', 'unverified': True,
                      'live': {'epoch': EPOCH, 'outcome': 'dispatched', 'kind': 'scroll'}}
        unknown = {'epoch': EPOCH, 'state': 'unknown', 'reason': 'dispatch_unknown', 'kind': 'scroll'}
        cases = [(dispatched, unknown),
                 ({**verified_reply('o2'), 'obs_id': 'o1'}, unknown),
                 ({**verified_reply('o2'), 'action': 'click'}, unknown),
                 ({**verified_reply('o2'), 'unverified': 0}, unknown),
                 ({**verified_reply('o2'), 'live': {'epoch': 'b' * 32, 'outcome': 'verified', 'kind': 'scroll'}}, unknown),
                 ({**verified_reply('o2'), 'live': {'epoch': EPOCH, 'outcome': 'verified', 'kind': 'set_amount'}}, unknown),
                 ({**verified_reply('o2'), 'live': {'epoch': EPOCH, 'outcome': 'verified', 'kind': 'scroll', 'x': 1}},
                  unknown),
                 ({'type': 'error', 'error': 'live_target_changed', 'effect': 'not_started'},
                  {'epoch': EPOCH, 'state': 'error', 'reason': 'dispatch_refused', 'kind': 'scroll'}),
                 ({'type': 'error', 'error': 'live_dispatch_failed', 'effect': 'unknown'}, unknown),
                 ('acted', unknown)]
        for reply, expected in cases:
            with self.subTest(reply=reply):
                driver = ScrollDriver(act_reply=reply)
                s, card = self.offer(driver)
                self.assertTrue(s._handle(req('confirm', card['token'])))
                self.assertEqual(self.fresh_replies(s)[-1], expected)
                self.assertEqual(len(driver.acts()), 1)

    def test_act_exception_is_unknown_once(self):
        driver = ScrollDriver(act_raises=True)
        s, card = self.offer(driver)
        self.assertTrue(s._handle(req('confirm', card['token'])))
        replies = self.fresh_replies(s)
        self.assertEqual(replies[-1], {'epoch': EPOCH, 'state': 'unknown', 'reason': 'dispatch_unknown', 'kind': 'scroll'})
        self.assertNotIn('peer text', json.dumps(replies))
        self.assertEqual(len(driver.acts()), 1)

    def test_wrong_token_expiry_and_new_speech_never_act(self):
        driver = ScrollDriver()
        s, card = self.offer(driver)
        self.assertTrue(s._handle(req('confirm', 'd' * 32)))
        self.assertEqual(self.fresh_replies(s)[-1]['reason'], 'token_invalid')

        now = [0.0]
        driver = ScrollDriver()
        s, card = self.offer(driver, clock=lambda: now[0])
        now[0] = lr.CARD_SECONDS + 1
        self.assertTrue(s._handle(req('confirm', card['token'])))
        self.assertEqual(self.fresh_replies(s)[-1]['reason'], 'confirmation_expired')

        driver2 = ScrollDriver()
        s, card = self.offer(driver2)
        self.assertTrue(s._handle(req('partial', '위로')))
        self.assertEqual(self.fresh_replies(s)[-1]['reason'], 'superseded')
        self.assertEqual(driver.acts() + driver2.acts(), [])

    def test_input_after_confirm_still_stops_before_the_act(self):
        driver = ScrollDriver()
        s, card = self.offer(driver)
        self.pipes.write(req('final', TEXT), close=False)       # arrives while the fresh look runs
        self.assertTrue(s._handle(req('confirm', card['token'])))
        self.assertEqual(self.fresh_replies(s)[-1], {'epoch': EPOCH, 'state': 'stopped', 'reason': 'superseded'})
        self.assertEqual(driver.acts(), [])

    def test_run_loop_card_then_close(self):
        driver = ScrollDriver()
        s = self.session(driver)
        self.pipes.write(req('final', TEXT))     # then the menu closes its input
        self.assertEqual(s.run(), ('stopped', 'input_closed'))
        self.assertEqual(driver.acts(), [])

    def test_partial_never_looks_or_acts(self):
        driver = ScrollDriver()
        s = self.session(driver, ScrollIntent())
        s._classify = lambda text, final=True, flows=(): ScrollIntent()   # even a scroll-shaped partial
        self.assertFalse(s._handle(req('partial', TEXT)))
        self.assertEqual(self.fresh_replies(s)[-1], {'epoch': EPOCH, 'state': 'preview', 'reason': 'listening'})
        self.assertEqual(driver.calls, [])

    def test_amount_card_confirm_never_takes_a_scroll_look(self):
        """A non-scroll card keeps its own complete item look; a stray scroll block there is malformed."""
        from tests.test_live_runtime import FakeDriver, AMOUNT, SECRET_TEXT, select_by_identifier, classify_by
        driver = FakeDriver()
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        s = lr.LiveSession(ARGS, driver, channel, classify=classify_by(AMOUNT), select=select_by_identifier)
        self.assertFalse(s._handle(req('final', SECRET_TEXT)))
        card = self.fresh_replies(s)[-1]
        self.assertEqual(card['kind'], 'set_amount')
        self.assertFalse({'direction', 'scroll_from', 'scroll_to'} & set(card))
        original = driver.observe

        def with_block(target, **kw):
            assert '_live_scroll' not in kw
            reply = original(target, **kw)
            reply['live']['scroll'] = ready()
            return reply
        driver.observe = with_block
        self.assertTrue(s._handle(req('confirm', card['token'])))
        self.assertEqual(self.fresh_replies(s)[-1]['reason'], 'snapshot_malformed')
        self.assertEqual(driver.acts(), [])


# ---------------------------------------------------------------- driver
class DriverGuardTests(unittest.TestCase):
    def driver(self, *, caps=CAPS, launcher=LAUNCHER, inherited=True):
        from haejo.helper import HelperDriver, InheritedHelperDriver
        cls = InheritedHelperDriver if inherited else HelperDriver
        d = object.__new__(cls)
        d.capabilities, d.launcher_capabilities = set(caps), frozenset(launcher)
        d._last_action_at = 0.0
        d.sent = []
        d._send = lambda msg: d.sent.append(msg) or {'type': 'acted'}
        return d

    def test_scroll_look_carries_only_the_flag(self):
        for inherited in (True, False):
            d = self.driver(inherited=inherited)
            d.observe(SAFARI, unhide=False, _live_scroll=True)
            self.assertEqual(d.sent, [{'type': 'observe', 'target': SAFARI, 'require_window': True,
                                       'live_scroll': True}])
            d.sent.clear()
            d.observe(SAFARI, unhide=False)
            self.assertNotIn('live_scroll', d.sent[0])

    def test_scroll_look_refused_unless_plain_and_supported(self):
        d = self.driver()
        for kwargs in [dict(unhide=True), dict(require_window=False), dict(window_identity=True),
                       dict(reveal=['x']), dict(document_token='t'), dict(_settle_after_action=False),
                       dict(mode='tree_short')]:
            with self.subTest(kwargs=kwargs):
                args = dict(unhide=False, _live_scroll=True)
                args.update(kwargs)
                self.assertEqual(d.observe(SAFARI, **args)['error'], 'invalid_observe_request')
        for flag in (1, 'yes', None):
            self.assertEqual(d.observe(SAFARI, unhide=False, _live_scroll=flag)['error'], 'invalid_observe_request')
        for caps, launcher in [(CAPS - {ls.HELPER_CAPABILITY}, LAUNCHER), (CAPS, frozenset())]:
            d = self.driver(caps=caps, launcher=launcher)
            self.assertEqual(d.observe(SAFARI, unhide=False, _live_scroll=True)['error'], 'scroll_not_supported')
            self.assertEqual(d.sent, [])

    def test_scroll_act_only_bound_and_supported(self):
        action = {'name': 'scroll_vertical', 'element_index': 17, 'to': 520}
        d = self.driver()
        self.assertEqual(d.act('o2', SAFARI, action, risk_class='confirm', approved=True, live_binding=BIND)['type'],
                         'acted')
        self.assertEqual(d.sent, [{'type': 'act', 'obs_id': 'o2', 'target': SAFARI, 'action': action,
                                   'live_binding': BIND}])          # no click deadline, no expect
        for kwargs in [dict(risk_class='confirm', approved=True), dict(risk_class='none', approved=True),
                       dict(risk_class='confirm', approved=True, live_binding=BIND, expect={'role': 'AXScrollArea'}),
                       dict(risk_class='confirm', approved=False, live_binding=BIND)]:
            with self.subTest(kwargs=kwargs):
                d = self.driver()
                self.assertEqual(d.act('o2', SAFARI, action, **kwargs)['error'], 'live_action_invalid')
                self.assertEqual(d.sent, [])
        for caps, launcher in [(CAPS - {ls.HELPER_CAPABILITY}, LAUNCHER), (CAPS, frozenset())]:
            d = self.driver(caps=caps, launcher=launcher)
            self.assertEqual(d.act('o2', SAFARI, action, risk_class='confirm', approved=True,
                                   live_binding=BIND)['error'], 'live_action_invalid')
            self.assertEqual(d.sent, [])

    def test_live_binding_never_carries_ordinary_scroll(self):
        d = self.driver()
        r = d.act('o2', SAFARI, {'name': 'scroll', 'element_index': 17, 'direction': 'down'},
                  risk_class='confirm', approved=True, live_binding=BIND)
        self.assertEqual(r['error'], 'live_action_invalid')
        self.assertEqual(d.sent, [])


if __name__ == '__main__':
    unittest.main()
