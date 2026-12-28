"""Haejo Live runtime: saved-Flow card and the fast post-write readback.

Real ``live_intent``, ``live_screen`` and ``live_flow`` against a fake driver
and a private temporary Flow store; never the user's library.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

from haejo import live_flow
from haejo import live_runtime as lr
try:
    from tests.test_live_flow import expense_snapshot, flow_json
    from tests.test_live_runtime import (AMOUNT, ARGS, EPOCH, FakeDriver, Intent, Pipes, classify_by,
                                         expense_items, req, select_by_identifier)
except ImportError:
    from test_live_flow import expense_snapshot, flow_json
    from test_live_runtime import (AMOUNT, ARGS, EPOCH, FakeDriver, Intent, Pipes, classify_by,
                                   expense_items, req, select_by_identifier)

PHRASE = '식비수정 플로우 실행해 줘'
NAME = '식비수정'
MEAL = 2            # element index of the meal amount field in expense_snapshot()


def strong(obs_id='o2', **over):
    reply = {'type': 'acted', 'action': 'set_value', 'obs_id': obs_id, 'unverified': False,
             'live': {'epoch': EPOCH, 'outcome': 'verified', 'kind': 'set_amount'}}
    reply.update(over)
    return reply


class FlowHarness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.store = os.path.join(tmp.name, 'flows')
        os.mkdir(self.store, 0o700)
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)
        self.sleeps = []

    def save(self, data=None, name=NAME, *, indent=2):
        path = os.path.join(self.store, name + '.json')
        with open(path, 'wb') as f:
            f.write(json.dumps(flow_json() if data is None else data, ensure_ascii=False, indent=indent).encode())
        os.chmod(path, 0o600)
        return path

    def driver(self, **kw):
        d = FakeDriver(expense_snapshot()['items'], **kw)
        def apply(drv, action):
            item = next(i for i in drv.items if i['index'] == action['element_index'])
            item['value'] = action['value']
            item['binding'] = 'f' * 64
        d.after_act = apply
        return d

    def session(self, driver, **kw):
        from haejo.live_intent import classify
        from haejo.live_screen import select
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        kw.setdefault('classify', classify)
        kw.setdefault('select', select)
        kw.setdefault('flow_directory', self.store)
        return lr.LiveSession(ARGS, driver, channel, sleep=self.sleeps.append, **kw)

    def offer(self, driver, text=PHRASE, **kw):
        self.pipes.write(req('final', text), close=False)
        s = self.session(driver, **kw)
        self.assertFalse(s._handle(s.channel.receive(s.deadline, clock=s.clock)))
        card = self.pipes.replies()[-1]
        self.pipes.out_r, s.channel.write_fd = os.pipe()
        self.pipes.out_w = s.channel.write_fd
        return s, card

    def confirm(self, s, token):
        s._handle(req('confirm', token))
        return self.pipes.replies()


class FlowCardTests(FlowHarness):
    def test_exact_name_offers_one_flow_card_and_writes_once(self):
        self.save()
        driver = self.driver()
        s, card = self.offer(driver)
        self.assertEqual(card['state'], 'confirm')
        self.assertEqual((card['kind'], card['reason'], card['row'], card['previous'], card['amount'], card['label']),
                         ('flow', 'awaiting_flow_confirmation', 2, 1000, 12000, '식비수정 · 금액'))
        self.assertEqual(driver.names(), ['observe', 'release_targets'])
        out = self.confirm(s, card['token'])
        self.assertEqual((out[-1]['state'], out[-1]['reason'], out[-1]['kind']), ('verified', 'value_matched', 'flow'))
        self.assertEqual(driver.names(), ['observe', 'release_targets', 'scope_window', 'observe', 'act', 'observe'])
        acts = driver.acts()
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0][3], {'name': 'set_value', 'element_index': MEAL, 'value': '12000'})
        self.assertEqual(acts[0][4]['live_binding'], expense_snapshot()['items'][1]['binding'])
        self.assertEqual(acts[0][4]['risk_class'], 'confirm')

    def test_names_listed_only_for_a_final_flow_phrase(self):
        self.save()
        driver = self.driver()
        with mock.patch.object(live_flow, 'live_names', wraps=live_flow.live_names) as listed:
            s = self.session(driver)
            s._handle(req('partial', PHRASE))
            s._handle(req('partial', '2번 행 금액을'))
            self.assertEqual(listed.call_count, 0)
            for text in ('2번 행 금액을 3000원으로', '저장 버튼 찾아줘', '제출해줘', '멈춰'):
                self.setUp()
                self.session(self.driver())._handle(req('final', text))
            self.assertEqual(listed.call_count, 0)
            self.setUp()
            self.save()
            self.session(self.driver())._handle(req('final', PHRASE))
            self.assertEqual(listed.call_count, 1)

    def test_missing_store_is_never_created(self):
        absent = os.path.join(self.root, 'nope', 'flows')
        driver = self.driver()
        s = self.session(driver, flow_directory=absent)
        self.assertTrue(s._handle(req('final', PHRASE)))
        # The saved names were looked up (none): the flow name is said as unknown.
        self.assertEqual((s.outcome), ('held', 'unknown_flow'))
        self.assertFalse(os.path.exists(os.path.dirname(absent)))
        self.assertEqual(driver.calls, [])

    def test_a_name_with_a_dash_is_held_before_any_read(self):
        # A dash may be a minus or a range in speech; docs/haejo-live.md says to use "_".
        for name, outcome in (('식비-수정', ('held', 'needs_clarification')), ('식비_수정', ('confirm', 'awaiting_flow_confirmation'))):
            with self.subTest(name=name):
                self.setUp()
                self.save(dict(flow_json(), name=name), name=name)
                driver = self.driver()
                s = self.session(driver)
                s._handle(req('final', f'{name} 플로우 실행해 줘'))
                self.assertEqual(s.outcome, outcome)
                self.assertEqual(driver.names(), [] if outcome[0] == 'held' else ['observe', 'release_targets'])

    def test_unsaved_or_unlisted_name_never_observes(self):
        driver = self.driver()
        s = self.session(driver, classify=classify_by({PHRASE: Intent('flow', flow_name=NAME)}),
                         select=select_by_identifier)
        s._handle(req('final', PHRASE))
        self.assertEqual(s.outcome, ('held', 'flow_unavailable'))
        self.assertEqual(driver.calls, [])

    def test_unsafe_or_malformed_flow_offers_nothing(self):
        bad_target = flow_json(target='com.example.Other')
        template = flow_json(value='{{x}}')
        wrong_field = flow_json(ident='haejo-live-nope-amount')
        for data in (bad_target, template, wrong_field):
            with self.subTest(data=data['target'] + data['steps'][0]['params']['value']):
                self.setUp()
                self.save(data)
                driver = self.driver()
                s = self.session(driver)
                s._handle(req('final', PHRASE))
                self.assertEqual(s.outcome, ('held', 'flow_unavailable'))
                self.assertNotIn('release_targets', driver.names())
                self.assertEqual(driver.acts(), [])
                self.assertTrue(all('token' not in r for r in self.pipes.replies()))

    def test_blank_target_holds_but_spoken_amount_may_fill_it(self):
        self.save()
        driver = self.driver()
        for it in driver.items:
            if it['role'] == 'AXTextField':
                it['value'] = ''            # every amount field blank / unreadable
        s = self.session(driver)
        s._handle(req('final', PHRASE))
        self.assertEqual(s.outcome, ('held', 'flow_unavailable'))
        replies = self.pipes.replies()
        self.assertTrue(all('token' not in r and 'previous' not in r for r in replies))
        self.assertNotIn('release_targets', driver.names())
        self.assertEqual(driver.acts(), [])
        # The ordinary explicit spoken write to the same blank field is unchanged.
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)
        s, card = self.offer(driver, '2번 행 금액을 3000원으로')
        self.assertEqual((card['state'], card['kind'], card['row'], card['amount']), ('confirm', 'set_amount', 2, 3000))
        self.assertNotIn('previous', card)
        out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['state'], 'verified')
        self.assertEqual([a[3] for a in driver.acts()], [{'name': 'set_value', 'element_index': MEAL, 'value': '3000'}])

    def test_incomplete_snapshot_holds(self):
        self.save()
        driver = self.driver(complete=False)
        s = self.session(driver)
        s._handle(req('final', PHRASE))
        self.assertEqual(s.outcome, ('held', 'snapshot_incomplete'))

    def test_flow_edited_deleted_or_rewritten_after_card(self):
        def edit(path):
            self.save(flow_json(value='13000'))
        def delete(path):
            os.unlink(path)
        def reformat(path):        # same meaning, different bytes: fingerprint differs
            self.save(indent=None)
        def loosen(path):
            os.chmod(path, 0o666)
        for change in (edit, delete, reformat, loosen):
            with self.subTest(change=change.__name__):
                self.setUp()
                path = self.save()
                driver = self.driver()
                s, card = self.offer(driver)
                change(path)
                out = self.confirm(s, card['token'])
                self.assertEqual((out[-1]['state'], out[-1]['reason']), ('error', 'flow_changed'))
                self.assertEqual(driver.acts(), [])

    def test_target_changed_after_card(self):
        for name, mutate in (('label', lambda d: d.items[1].update(label='식비 금액')),
                             ('value', lambda d: d.items[1].update(value='1100')),
                             ('reorder', lambda d: (d.items[0].update(frame=[100, 150, 120, 24]),
                                                    d.items[1].update(frame=[100, 100, 120, 24])))):
            with self.subTest(name=name):
                self.setUp()
                self.save()
                driver = self.driver()
                s, card = self.offer(driver)
                mutate(driver)
                out = self.confirm(s, card['token'])
                self.assertEqual(out[-1]['state'], 'error')
                self.assertIn(out[-1]['reason'], ('target_changed', 'flow_changed'))
                self.assertEqual(driver.acts(), [])

    def test_speech_or_expiry_after_flow_card(self):
        self.save()
        driver = self.driver()
        s, card = self.offer(driver)
        self.assertTrue(s._handle(req('final', '네')))
        self.assertEqual(s.outcome, ('stopped', 'superseded'))
        self.setUp()
        self.save()
        now = [10.0]
        driver = self.driver()
        s, card = self.offer(driver, clock=lambda: now[0])
        now[0] += lr.CARD_SECONDS
        self.confirm(s, card['token'])
        self.assertEqual(s.outcome, ('stopped', 'confirmation_expired'))
        self.assertEqual(driver.acts(), [])
        self.assertNotIn('scope_window', driver.names())

    def test_reply_and_log_free_of_store_paths(self):
        self.save()
        s, card = self.offer(self.driver())
        self.assertNotIn(self.store, json.dumps(card, ensure_ascii=False))
        self.assertNotIn('haejo-live-meal', json.dumps(card, ensure_ascii=False))


class FastReadbackTests(FlowHarness):
    """After the helper's own verified write, read at once; repeat only the read, boundedly."""

    def amount_session(self, driver):
        return self.session(driver, classify=classify_by(AMOUNT), select=select_by_identifier)

    def run_amount(self, driver):
        driver.items = expense_items()
        s = self.amount_session(driver)
        s._handle(req('final', next(iter(AMOUNT))))
        token = s.card.token
        s._handle(req('confirm', token))
        return s, self.pipes.replies()

    def observe_kwargs(self, driver):
        return [c[2] for c in driver.observes()]

    def test_strong_evidence_reads_immediately_once(self):
        driver = FakeDriver(act_reply=strong())
        driver.after_act = lambda d, a: d.items[0].update(value=a['value'], binding='e' * 64)
        s, out = self.run_amount(driver)
        self.assertEqual(out[-1]['state'], 'verified')
        self.assertEqual(self.observe_kwargs(driver)[-1], {'unhide': False, '_settle_after_action': False})
        self.assertEqual(len(driver.observes()), 3)
        self.assertEqual(self.sleeps, [])

    def test_lagging_tree_is_reread_but_input_never_repeated(self):
        driver = FakeDriver(act_reply=strong())
        reads = []
        def lag(d):
            if d.acts():
                reads.append(1)
                if len(reads) == 2:
                    d.items[0].update(value='5000', binding='e' * 64)
        driver.on_observe = lag
        s, out = self.run_amount(driver)
        self.assertEqual(out[-1]['state'], 'verified')
        self.assertEqual(len(reads), 2)
        self.assertEqual(self.sleeps, [lr.READBACK_GAP_SECONDS])
        self.assertEqual(len(driver.acts()), 1)

    def test_bounded_reads_then_dispatched(self):
        driver = FakeDriver(act_reply=strong())     # the tree never shows the value
        s, out = self.run_amount(driver)
        self.assertEqual((out[-1]['state'], out[-1]['reason']), ('dispatched', 'readback_mismatch'))
        self.assertEqual(len(driver.observes()), 2 + lr.READBACK_READS)
        self.assertEqual(len(self.sleeps), lr.READBACK_READS - 1)
        self.assertEqual(len(driver.acts()), 1)

    def test_weak_or_foreign_evidence_uses_ordinary_settled_read(self):
        weak = [{'type': 'acted'},
                strong(unverified=True),
                strong(obs_id='other'),
                strong(live={'epoch': 'b' * 32, 'outcome': 'verified', 'kind': 'set_amount'}),
                strong(live={'epoch': EPOCH, 'outcome': 'dispatched', 'kind': 'set_amount'}),
                strong(live={'epoch': EPOCH, 'outcome': 'verified', 'kind': 'submit'}),
                strong(action='click')]
        for reply in weak:
            with self.subTest(reply=reply):
                self.setUp()
                driver = FakeDriver(act_reply=reply)
                s, out = self.run_amount(driver)
                self.assertEqual(self.observe_kwargs(driver)[-1], {'unhide': False})
                self.assertEqual(len(driver.observes()), 3)
                self.assertEqual(self.sleeps, [])
                self.assertEqual(out[-1]['state'], 'dispatched')

    def test_flow_write_uses_fast_read_too(self):
        self.save()
        driver = self.driver(act_reply=strong())
        s, card = self.offer(driver)
        out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['state'], 'verified')
        self.assertEqual(self.observe_kwargs(driver)[-1], {'unhide': False, '_settle_after_action': False})


class RealObserveSettleTests(unittest.TestCase):
    """The real HelperDriver honours _settle_after_action=False without the settle loop."""

    def test_no_settle_wait_after_action(self):
        from haejo.helper import HelperDriver
        d = HelperDriver.__new__(HelperDriver)
        d.capabilities = set()
        sent = []
        d._send = lambda msg: sent.append(msg) or {'type': 'observation', 'obs_id': 'x', 'tree': 't'}
        d._last_action_at = lr.time.monotonic()      # an action just happened
        with mock.patch('haejo.helper.time.sleep', side_effect=AssertionError('waited')):
            d.observe('com.apple.Safari', unhide=False, _settle_after_action=False)
        self.assertEqual(len(sent), 1)


if __name__ == '__main__':
    unittest.main()
