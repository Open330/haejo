"""Haejo Live preview budget on the real HelperDriver.observe path.

A partial preview is a best-effort highlight. It reads the app once and never
waits out the driver's window-list retry, so a busy app cannot hold a newer
final or stop behind it. Finals keep that retry and always look fresh.

The driver is the real ``HelperDriver`` made with ``__new__``: only ``_send``
(the wire) and the helper module's clock and sleep are fakes. Nothing here
starts a helper or touches an app, screen or microphone.
"""
import json
import types
import unittest
from dataclasses import dataclass
from unittest import mock

from haejo import helper as helper_module
from haejo import live_runtime as lr

EPOCH = 'b' * 32
ARGS = lr.LiveArgs('com.apple.Safari', 4242, 77, EPOCH)
BUSY = {'type': 'error', 'error': 'window_list_unavailable'}


@dataclass(frozen=True)
class Intent:
    kind: str
    query: str = ''
    row: int | None = None
    amount: int | None = None
    corrected: bool = False
    reason: str = ''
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


def select_by_identifier(snapshot, intent, *, anchor=None, pointer=None):
    for it in snapshot['items']:
        if it['identifier'] and it['identifier'] == intent.query:
            return Cand(it['index'], it['role'], it['identifier'], it['label'], tuple(it['frame']),
                        it['binding'], it['value'], 1, None, it['enabled'])
    return None


def observation(value, y=60):
    items = [{'index': 1, 'role': 'AXTextField', 'label': '교통비 금액', 'identifier': 'haejo-live-trip-amount',
              'frame': [10, y, 100, 22], 'focused': False, 'enabled': True, 'binding': format(2, '064x'),
              'value': value}]
    return {'type': 'observation', 'obs_id': 'o1', 'tree': 'x',
            'live': {'epoch': EPOCH, 'pid': 4242, 'window_id': 77, 'window_frame': [0, 0, 800, 600],
                     'complete': True, 'items': items}}


REFUSED = {'type': 'error', 'error': 'app_control_not_allowed', 'effect': 'not_started'}


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += max(0.0, seconds)


class Wire:
    """The helper socket: scripted observe replies, each costing ``cost`` seconds."""

    def __init__(self, clock, replies, cost=0.0):
        self.clock, self.replies, self.cost = clock, list(replies), cost
        self.sent = []

    def __call__(self, message):
        self.sent.append(json.loads(json.dumps(message)))
        if message['type'] == 'release_targets':
            return {'type': 'targets_released', 'observation_invalidated': True}
        if message['type'] != 'observe':
            return {'type': 'error', 'error': 'unexpected'}
        self.clock.now += self.cost
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return json.loads(json.dumps(reply))

    def kinds(self):
        return [m['type'] for m in self.sent]


class Channel:
    def __init__(self):
        self.replies = []

    def send(self, state, reason, **fields):
        self.replies.append((state, reason, fields))

    def pending(self):
        return False


def real_driver(wire):
    driver = helper_module.HelperDriver.__new__(helper_module.HelperDriver)
    driver._last_action_at = 0.0
    driver.capabilities = ('session.window_scope', 'session.release_targets')
    driver._window_scope = (ARGS.bundle, ARGS.window_id)     # run_live pinned it
    driver._send = wire
    return driver


class PreviewBudgetTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        patcher = mock.patch.object(helper_module, 'time',
                                    types.SimpleNamespace(monotonic=self.clock.monotonic, sleep=self.clock.sleep))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.channel = Channel()
        self.mapping = {
            ('p', False): Intent('hold', reason='partial', query='haejo-live-trip-amount', amount=5000),
            ('f', True): Intent('set_amount', query='haejo-live-trip-amount', amount=5000),
            ('l', True): Intent('locate', query='haejo-live-trip-amount'),
        }

    def session(self, wire):
        classify = lambda text, *, final=True: self.mapping[(text, final)]
        return lr.LiveSession(ARGS, real_driver(wire), self.channel, classify=classify,
                              select=select_by_identifier, clock=self.clock.monotonic)

    def observes(self, wire):
        return [m for m in wire.sent if m['type'] == 'observe']

    def test_busy_preview_reads_once_and_yields_the_lease(self):
        wire = Wire(self.clock, [BUSY])
        s = self.session(wire)
        started = self.clock.now
        s._handle({'type': 'partial', 'text': 'p'})
        self.assertEqual(wire.kinds(), ['observe', 'release_targets'])    # one read, no retry
        self.assertEqual(self.clock.sleeps, [])
        self.assertEqual(self.clock.now, started)
        self.assertIsNone(s.driver._window_scope)                         # lease released
        self.assertFalse(s._pinned)
        self.assertEqual(self.channel.replies, [('preview', 'observe_failed', {})])
        self.assertIsNone(s._cache)

    def test_busy_preview_never_shows_an_earlier_snapshot(self):
        wire = Wire(self.clock, [observation('1200'), BUSY, observation('3400', y=90)])
        s = self.session(wire)
        s._handle({'type': 'partial', 'text': 'p'})
        self.clock.now += 2.5                                            # past the preview cache
        s._handle({'type': 'partial', 'text': 'p'})
        s._handle({'type': 'partial', 'text': 'p'})                       # app answers again
        self.assertEqual([(r[0], r[1], r[2].get('previous'), r[2].get('target_frame'))
                          for r in self.channel.replies],
                         [('preview', 'target_preview', 1200, [10.0, 60.0, 100.0, 22.0]),
                          ('preview', 'observe_failed', None, None),
                          ('preview', 'target_preview', 3400, [10.0, 90.0, 100.0, 22.0])])
        self.assertEqual(wire.kinds(), ['observe', 'release_targets'] * 3)   # re-pinned locally each time
        self.assertEqual(self.clock.sleeps, [])
        self.assertTrue(all(m.get('target') == ARGS.bundle for m in self.observes(wire)))

    def test_healthy_previews_share_one_snapshot_within_two_seconds(self):
        wire = Wire(self.clock, [observation('1200')])
        s = self.session(wire)
        s._handle({'type': 'partial', 'text': 'p'})
        self.clock.now += 1.9
        s._handle({'type': 'partial', 'text': 'p'})
        self.assertEqual(len(self.observes(wire)), 1)
        self.assertEqual([r[1] for r in self.channel.replies], ['target_preview', 'target_preview'])

    def test_slow_preview_is_not_reused_past_two_seconds_from_its_start(self):
        wire = Wire(self.clock, [observation('1200'), observation('3400')], cost=2.2)
        s = self.session(wire)
        s._handle({'type': 'partial', 'text': 'p'})
        s._handle({'type': 'partial', 'text': 'p'})        # the first look began 2.2 s ago
        self.assertEqual(len(self.observes(wire)), 2)
        self.assertEqual([r[2].get('previous') for r in self.channel.replies], [1200, 3400])

    def test_final_after_busy_preview_still_retries_and_reads_fresh(self):
        wire = Wire(self.clock, [observation('1200'), BUSY, BUSY, observation('3400', y=90)])
        s = self.session(wire)
        s._handle({'type': 'partial', 'text': 'p'})
        self.clock.now += 2.5
        s._handle({'type': 'partial', 'text': 'p'})                       # busy: one read only
        self.assertEqual(len(self.observes(wire)), 2)
        self.assertFalse(s._handle({'type': 'final', 'text': 'f'}))        # a card waits; nothing confirmed
        self.assertEqual(len(self.observes(wire)), 4)                     # busy once more, then fresh
        self.assertEqual(self.clock.sleeps, [0.25])
        state, reason, fields = self.channel.replies[-1]
        self.assertEqual((state, reason), ('confirm', 'awaiting_confirmation'))
        self.assertEqual((fields['previous'], fields['amount']), (3400, 5000))
        self.assertEqual(fields['target_frame'], [10.0, 90.0, 100.0, 22.0])
        self.assertNotIn('_settle_after_action', json.dumps(wire.sent))
        self.assertEqual(wire.kinds()[-1], 'release_targets')             # the card yields the app

    def test_refused_app_is_named_and_partials_ask_once(self):
        wire = Wire(self.clock, [REFUSED, REFUSED, observation('3400')])
        s = self.session(wire)
        for _ in range(3):
            s._handle({'type': 'partial', 'text': 'p'})
            self.clock.now += 2.5
        self.assertEqual(len(self.observes(wire)), 1)      # every read opens the macOS prompt again
        self.assertEqual(self.channel.replies, [('preview', 'app_control_not_allowed', {})] * 3)
        self.assertTrue(s._handle({'type': 'final', 'text': 'l'}))
        self.assertEqual(len(self.observes(wire)), 2)      # once more, and no window-list retry
        self.assertEqual(self.channel.replies[-1][:2], ('error', 'app_control_not_allowed'))

    def test_final_after_the_person_allowed_the_app_goes_on(self):
        wire = Wire(self.clock, [REFUSED, observation('3400')])
        s = self.session(wire)
        s._handle({'type': 'partial', 'text': 'p'})
        s._handle({'type': 'final', 'text': 'f'})
        self.assertEqual(self.channel.replies[-1][:2], ('confirm', 'awaiting_confirmation'))

    def test_final_alone_keeps_the_window_list_retry(self):
        wire = Wire(self.clock, [BUSY])
        s = self.session(wire)
        started = self.clock.now
        self.assertTrue(s._handle({'type': 'final', 'text': 'l'}))
        self.assertGreater(len(self.observes(wire)), 1)
        self.assertGreaterEqual(self.clock.now - started, helper_module.WINDOW_LIST_WAIT_SECONDS)
        self.assertEqual(self.channel.replies[-1][:2], ('error', 'observe_failed'))


if __name__ == '__main__':
    unittest.main()
