"""Independent acceptance of Haejo Live across the real modules.

Each run drives the real `live_runtime.run_live` with the real `live_intent`
classifier, the real `live_screen` selector, the real `cli._make_driver`
(`InheritedHelperDriver` under `AccessLoggingDriver`) and the real
`AccessLog`, over real private pipes (menu side) and a real socketpair (helper
side). Only the far end is simulated: `SimulatedHelper` answers the ordinary
L2 frames strictly and applies accepted input to the expense fixture's
in-memory ledger, which is the judge of what happened. No launcher, app,
screen, microphone or network is touched; the preflight verdict is injected.
"""
import json
import os
import re
import secrets
import select
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from haejo import helper as helper_module
from haejo.access_log import AccessLog, current
from haejo.live_runtime import run_live

try:
    from tests.fixtures.live_test_transport import (BUNDLE, PID, SIMULATED_SAFARI, WINDOW, ExpenseScene,
                                                    SimulatedHelper, TOOLBAR)
except ImportError:
    from fixtures.live_test_transport import (BUNDLE, PID, SIMULATED_SAFARI, WINDOW, ExpenseScene,
                                              SimulatedHelper, TOOLBAR)
try:
    from tests.fixtures.live_log_check import receipt_payload
except ImportError:
    from fixtures.live_log_check import receipt_payload

AMOUNT_CORRECTED = '두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마'
AMOUNT_CORRECTED_SHORT = '두 번째 줄 3만 원… 아니, 5만 원. 제출하지 마'
REPLY_KEYS = {'epoch', 'state', 'reason', 'label', 'amount', 'previous', 'row', 'kind', 'token',
              'window_frame', 'target_frame', 'number', 'reference'}
HEX64 = re.compile(r'[0-9a-f]{64}')
STATES = {'preview', 'located', 'confirm', 'held', 'stopped', 'verified', 'dispatched', 'unknown', 'error'}
FOOD_AMOUNT = 'haejo-live-food-amount'
FOOD_SUBMIT = 'haejo-live-food-submit'
WHERE_IS_FOOD = '식비 칸 어디야?'
NEIGHBOR_PHRASES = ('그거 말고 옆에 거', '아니, 오른쪽 거')
BOLD_FRAME = TOOLBAR[0][2]
ITALIC_FRAME = TOOLBAR[1][2]


class LiveRun:
    """One directive: one launch, one fresh epoch, one helper connection."""

    def __init__(self, scene, log_root, *, verdict='ready', pid=PID, bundle=BUNDLE):
        self.epoch, self.bundle = secrets.token_hex(16), bundle
        self.helper = SimulatedHelper(scene, self.epoch, pid=pid, bundle=bundle).start()
        self.in_r, self.in_w = os.pipe()
        self.out_r, self.out_w = os.pipe()
        self.replies, self._buffer, self.code = [], b'', None
        self.sent = []          # every request line, for privacy checks
        self.log = AccessLog('live', root=log_root)
        fd = os.dup(self.helper.python_end.fileno())
        self.helper.python_end.close()
        self._env = mock.patch.dict(os.environ, {'HAEJO_LIVE_EPOCH': self.epoch, 'HAEJO_HELPER_FD': str(fd)})
        self._env.start()
        helper_module.InheritedHelperDriver._shared = None
        self._thread = threading.Thread(target=self._run, args=(verdict,), daemon=True)
        self._thread.start()

    def _run(self, verdict):
        token = current.set(self.log)
        code = 1
        try:
            # The launcher keeps the epoch off the child's argv; it arrives in the environment.
            code = run_live([self.bundle, str(PID), str(WINDOW)], preflight=lambda: {'verdict': verdict},
                            read_fd=self.in_r, write_fd=self.out_w, platform='darwin', log=self.log)
        finally:
            self.code = code
            current.reset(token)
            self.log.finish(code)
            self.log.close()

    def send(self, kind, text=None, *, token=None, epoch=None, reference=None):
        message = {'epoch': epoch or self.epoch, 'type': kind}
        message['token' if kind == 'confirm' else 'text'] = token if kind == 'confirm' else text
        if reference is not None:
            message['reference'] = reference
        self.send_raw(message)

    def send_raw(self, message):
        line = json.dumps(message, ensure_ascii=False)
        self.sent.append(line)
        os.write(self.in_w, (line + '\n').encode())

    def reply(self, timeout=10.0):
        deadline = time.monotonic() + timeout
        while b'\n' not in self._buffer:
            ready, _, _ = select.select([self.out_r], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                raise AssertionError('no reply from the live runtime')
            chunk = os.read(self.out_r, 65536)
            if not chunk:
                raise AssertionError('reply channel closed')
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b'\n', 1)
        reply = json.loads(line.decode('utf-8'))
        self.replies.append(reply)
        return reply

    def finish(self):
        """Close the menu's input like the app does, then collect everything."""
        if self.in_w is not None:
            os.close(self.in_w)
            self.in_w = None
        self._thread.join(15)
        alive = self._thread.is_alive()
        os.close(self.out_w)
        while True:
            chunk = os.read(self.out_r, 65536)
            if not chunk:
                break
            self._buffer += chunk
        for line in self._buffer.split(b'\n'):
            if line.strip():
                self.replies.append(json.loads(line.decode('utf-8')))
        self._buffer = b''
        shared = helper_module.InheritedHelperDriver._shared
        if shared is not None and getattr(shared, '_sock', None) is not None:
            try:
                shared._sock.close()
            except OSError:
                pass
        helper_module.InheritedHelperDriver._shared = None
        self._env.stop()
        self.helper.close()
        for fd in (self.in_r, self.out_r):
            os.close(fd)
        if alive:
            raise AssertionError('live runtime did not end after its input closed')
        return self.code

    def acts(self):
        return self.helper.frames_of('act')


class LiveAcceptance(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.log_root = Path(self._tmp.name) / 'Logs'
        self.scene = ExpenseScene()
        self.runs = []
        helper_module.InheritedHelperDriver._shared = None

    def tearDown(self):
        for run in self.runs:
            if run.in_w is not None:
                try:
                    run.finish()
                except Exception:
                    pass
        helper_module.InheritedHelperDriver._shared = None
        self._tmp.cleanup()

    def start(self, **kwargs):
        run = LiveRun(self.scene, self.log_root, **kwargs)
        self.runs.append(run)
        return run

    # -- shared checks
    def assert_contract(self, run):
        for reply in run.replies:
            self.assertLessEqual(set(reply), REPLY_KEYS)
            self.assertEqual(reply['epoch'], run.epoch)
            self.assertIn(reply['state'], STATES)
            self.assertRegex(reply['reason'], r'^[a-z][a-z0-9_]*$')
            if 'token' in reply:
                self.assertEqual(reply['state'], 'confirm')
                self.assertRegex(reply['token'], r'^[0-9a-f]{32}$')
            if 'reference' in reply:
                # Passive locate digest only: never with a card, a write or a preview.
                self.assertEqual((reply['state'], reply.get('kind')), ('located', 'locate'), reply)
                self.assertRegex(reply['reference'], HEX64)
                self.assertNotIn(reply['reference'], {f.get('live_binding') for f in run.acts()})
                self.assertNotIn(reply['reference'], self.bindings_seen(run))
        self.assertEqual(self.helper_violations(run), [])
        self.assertFalse(run.helper.leased, 'target leases outlived the directive')
        if run.helper.frames:
            self.assertEqual(run.helper.frames[-1]['type'], 'release_targets')

    def helper_violations(self, run):
        return run.helper.violations

    @staticmethod
    def bindings_seen(run):
        return {item['binding'] for line in run.helper.sent_replies for item in line.get('live', {}).get('items', ())
                if item['binding']}

    def references(self, run):
        sent = [json.loads(line).get('reference') for line in run.sent]
        return {r for r in [*sent, *(reply.get('reference') for reply in run.replies)] if isinstance(r, str)}

    def assert_private(self, run, secrets_):
        """Spoken text, labels, values and tokens stay out of logs and helper frames."""
        log_text = run.log.path.read_text(encoding='utf-8') if run.log.path else ''
        self.assertTrue(log_text, 'live run left no access receipt')
        bindings = [f.get('live_binding') for f in run.acts()]
        tokens = [r['token'] for r in run.replies if 'token' in r]
        references = self.references(run)
        # Raw text for words, labels, references and tokens; every secret (amounts too)
        # against the receipt payload, whose own clock and pid digits are masked.
        payload = receipt_payload(log_text)
        for secret in [*secrets_, *filter(None, bindings), *tokens, *references]:
            if not secret.isdigit():
                self.assertNotIn(secret, log_text)
            self.assertNotIn(secret, payload)
        events = [json.loads(line) for line in log_text.splitlines()]
        self.assertTrue(any(e.get('event') == 'task_result' for e in events))
        helper_text = ''.join(run.helper.raw)
        for secret in [*secrets_, *references]:
            if not secret.isdigit():
                self.assertNotIn(secret, helper_text)
        self.assertFalse(any('reference' in frame for frame in run.helper.frames))
        for reply in run.replies:
            self.assertNotIn('text', reply)

    def ledger(self):
        return self.scene.ledger.snapshot()

    def element(self, identifier):
        return self.scene.element(identifier=identifier)

    def card(self, run, utterance=AMOUNT_CORRECTED):
        run.send('final', utterance)
        card = run.reply()
        self.assertEqual(card['state'], 'confirm', card)
        self.assertEqual(run.acts(), [])
        return card

    # ------------------------------------------------------------ locate
    def test_where_is_bold_is_located_with_zero_inputs(self):
        run = self.start()
        run.send('final', '굵게 하는 버튼이 어디야?')
        done = run.reply()
        self.assertEqual(run.finish(), 0)
        self.assertEqual(done['state'], 'located', done)
        self.assertEqual(done.get('kind'), 'locate')
        self.assertEqual(done.get('target_frame'), BOLD_FRAME)
        self.assertEqual(run.acts(), [])
        self.assertEqual(self.ledger()['inputs'], [])
        self.assert_contract(run)

    def test_partial_bold_then_dont_bold_has_no_effect(self):
        run = self.start()
        run.send('partial', '굵게')
        self.assertEqual(run.reply()['state'], 'preview')
        run.send('final', '굵게 하지 마')
        done = run.reply()
        run.finish()
        self.assertIn(done['state'], ('held', 'stopped'))
        self.assertFalse(any(r['state'] == 'confirm' for r in run.replies))
        self.assertEqual(run.acts(), [])
        self.assertEqual(self.ledger()['inputs'], [])
        self.assert_contract(run)

    def test_not_that_the_one_next_to_it_never_undoes(self):
        run = self.start()
        run.send('partial', '굵게 버튼이 어디야')
        run.reply()
        run.send('final', '그거 아니고 옆에 거')
        done = run.reply()
        run.finish()
        self.assertNotIn(done['state'], ('confirm', 'verified', 'dispatched', 'unknown'))
        self.assertNotIn('undo', done['reason'])
        self.assertIn(done.get('kind'), (None, 'locate'))
        self.assertEqual(run.acts(), [])
        self.assertEqual(self.ledger()['inputs'], [])
        self.assert_contract(run)

    # ------------------------------------------------------------ follow-up locate across directives
    def locate_food(self):
        """'식비 칸 어디야?' in its own directive; returns the reply's passive reference."""
        run = self.start()
        run.send('final', WHERE_IS_FOOD)
        done = run.reply()
        self.assertEqual(run.finish(), 0)
        self.assertEqual((done['state'], done.get('kind'), done.get('target_frame')),
                         ('located', 'locate', self.element(FOOD_AMOUNT)['frame']), done)
        self.assertRegex(done.get('reference', ''), HEX64)
        self.assertEqual(run.acts(), [])
        self.assert_contract(run)
        self.assert_private(run, [WHERE_IS_FOOD, '식비'])
        return done['reference']

    def test_next_directive_finds_the_neighbor_from_the_reference_alone(self):
        self.assertIsNone(self.scene.focused)      # no pointer, no focus anywhere
        reference = self.locate_food()
        self.assertEqual(self.locate_food(), reference, 'the digest must not depend on the epoch')
        submit = self.element(FOOD_SUBMIT)['frame']
        for phrase in NEIGHBOR_PHRASES:
            with self.subTest(phrase=len(phrase)):
                run = self.start()
                run.send('partial', phrase, reference=reference)
                preview = run.reply()
                run.send('final', phrase, reference=reference)
                done = run.reply()
                run.finish()
                self.assertEqual((preview['state'], preview.get('target_frame')), ('preview', submit), preview)
                self.assertEqual((done['state'], done.get('kind'), done.get('target_frame')),
                                 ('located', 'locate', submit), done)
                self.assertNotIn('reference', done, 'a relative result must not hand on a reference')
                self.assertEqual(run.acts(), [])
                self.assert_contract(run)
                self.assert_private(run, [phrase, WHERE_IS_FOOD, '식비'])
        without = self.start()
        without.send('final', NEIGHBOR_PHRASES[0])
        done = without.reply()
        without.finish()
        self.assertEqual(done['state'], 'held', done)
        self.assertNotIn('target_frame', done)
        self.assertEqual(self.ledger()['inputs'], [])

    def test_stale_reference_is_held_and_never_falls_back_to_focus(self):
        changes = {
            'value_changed': lambda: self.scene.ledger.control('set_value', key='food', value='20000'),
            'rows_reordered': lambda: self.scene.ledger.control('reorder', order=['food', 'transport', 'books']),
            'unknown_digest': None,
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.scene.ledger.reset()
                self.scene.focused = None
                reference = self.locate_food() if change else secrets.token_hex(32)
                if change:
                    change()
                self.scene.focused = 'format-bold'     # fresh focus exists and must not be used
                run = self.start()
                run.send('partial', NEIGHBOR_PHRASES[1], reference=reference)
                preview = run.reply()
                run.send('final', NEIGHBOR_PHRASES[1], reference=reference)
                done = run.reply()
                run.finish()
                self.assertNotIn('target_frame', preview, preview)
                self.assertEqual((done['state'], done['reason']), ('held', 'reference_stale'), done)
                self.assertNotIn('target_frame', done)
                self.assertNotIn('reference', done)
                self.assertEqual(run.acts(), [])
                self.assert_contract(run)
        self.scene.focused = None

    def name_then_neighbor(self, final, final_reference, partial_reference):
        """'굵게' previewed, then one relative final, in one directive; (preview, final reply).

        The menu's LiveChannel sends the held reference with every partial and the
        final of a directive, so ``partial_reference`` is either that same value or
        None (the legacy wire shape).
        """
        run = self.start()
        run.send('partial', '굵게 버튼이 어디야', reference=partial_reference)
        preview = run.reply()
        run.send('final', final, reference=final_reference)
        done = run.reply()
        self.assertEqual(run.finish(), 0)
        self.assertEqual((preview['state'], preview.get('target_frame')), ('preview', BOLD_FRAME), preview)
        self.assertNotIn('reference', preview)
        self.assertNotIn('reference', done, 'a relative result must not hand on a reference')
        self.assertEqual(run.acts(), [])
        self.assert_contract(run)
        self.assert_private(run, [final, '굵게', WHERE_IS_FOOD, '식비'])
        return preview, done

    def test_an_uncorrected_neighbor_keeps_the_name_said_in_the_same_directive(self):
        reference = self.locate_food()
        for partial_reference in (None, reference):
            with self.subTest(partial_reference=partial_reference is not None):
                _, done = self.name_then_neighbor('옆에 거', reference, partial_reference)
                self.assertEqual((done['state'], done.get('kind'), done.get('target_frame')),
                                 ('located', 'locate', ITALIC_FRAME), done)
        self.assertEqual(self.ledger()['inputs'], [])
        self.assertEqual(self.ledger()['submissions'], [])

    def test_a_correction_follows_the_verified_reference_over_a_transient_name(self):
        reference = self.locate_food()
        submit = self.element(FOOD_SUBMIT)['frame']
        self.assertNotIn(submit, (BOLD_FRAME, ITALIC_FRAME))
        for phrase in NEIGHBOR_PHRASES:
            for partial_reference in (None, reference):
                with self.subTest(phrase=len(phrase), partial_reference=partial_reference is not None):
                    _, done = self.name_then_neighbor(phrase, reference, partial_reference)
                    # "No, the one next to it" corrects what the previous directive found:
                    # food's submit beside the verified food field, never 굵게's neighbour.
                    self.assertEqual((done['state'], done.get('kind'), done.get('target_frame')),
                                     ('located', 'locate', submit), done)
        self.assertEqual(self.ledger()['inputs'], [])
        self.assertEqual(self.ledger()['submissions'], [])

    def test_a_correction_with_a_stale_reference_is_held_despite_a_valid_name(self):
        changes = {
            'value_changed': lambda: self.scene.ledger.control('set_value', key='food', value='20000'),
            'unknown_digest': None,
        }
        for name, change in changes.items():
            for phrase in NEIGHBOR_PHRASES:
                for same_on_partial in (False, True):
                    with self.subTest(name, phrase=len(phrase), partial_reference=same_on_partial):
                        self.scene.ledger.reset()
                        self.scene.focused = None
                        reference = self.locate_food() if change else secrets.token_hex(32)
                        if change:
                            change()
                        self.scene.focused = 'format-bold'     # fresh focus exists and must not be used
                        _, done = self.name_then_neighbor(phrase, reference, reference if same_on_partial else None)
                        # Neither 굵게's neighbour nor focus stands in for the stale reference.
                        self.assertEqual((done['state'], done['reason'], done.get('kind')),
                                         ('held', 'reference_stale', 'locate'), done)
                        for key in ('target_frame', 'window_frame', 'label'):
                            self.assertNotIn(key, done)
                        self.assertEqual(self.ledger()['inputs'], [])
                        self.assertEqual(self.ledger()['submissions'], [])
        self.scene.focused = None

    def test_reference_never_selects_a_deictic_target_or_authorizes_input(self):
        reference = self.locate_food()
        food = [self.element(FOOD_AMOUNT)['frame'], self.element(FOOD_SUBMIT)['frame']]
        with self.subTest('이거 without focus'):
            run = self.start()
            run.send('final', '이거 어디야?', reference=reference)
            done = run.reply()
            run.finish()
            self.assertNotEqual(done['state'], 'located', done)
            self.assertNotIn(done.get('target_frame'), food)
            self.assert_contract(run)
        with self.subTest('이거 uses only fresh focus'):
            self.scene.focused = 'format-bold'
            run = self.start()
            run.send('final', '이거 어디야?', reference=reference)
            done = run.reply()
            run.finish()
            self.scene.focused = None
            self.assertEqual((done['state'], done.get('target_frame')), ('located', BOLD_FRAME), done)
            self.assert_contract(run)
        with self.subTest('이거 제출해'):
            run = self.start(bundle=SIMULATED_SAFARI)
            run.send('final', '이거 제출해', reference=reference)
            done = run.reply()
            run.finish()
            self.assertNotIn(done['state'], ('confirm', 'dispatched', 'verified', 'unknown'), done)
            self.assertEqual(run.acts(), [])
            self.assert_contract(run)
        with self.subTest('a write ignores the reference and a confirm may not carry one'):
            run = self.start()
            run.send('final', AMOUNT_CORRECTED, reference=reference)
            card = run.reply()
            self.assertEqual((card['state'], card.get('kind'), card.get('amount'), card.get('row')),
                             ('confirm', 'set_amount', 50000, 2), card)
            self.assertNotIn('reference', card)
            run.send_raw({'epoch': run.epoch, 'type': 'confirm', 'token': card['token'], 'reference': reference})
            done = run.reply()
            run.finish()
            self.assertEqual(done['state'], 'error', done)
            self.assertEqual(run.acts(), [])
            self.assert_contract(run)
            self.assert_private(run, [AMOUNT_CORRECTED, '식비'])
        self.assertEqual(self.ledger()['inputs'], [])
        self.assertEqual(self.ledger()['submissions'], [])

    def test_malformed_reference_is_rejected_before_any_observation(self):
        bad = ['A' * 64, 'a' * 63, 'a' * 65, 'g' * 64, ' ' + 'a' * 63, 'a' * 64 + '\n', '', None, 7, ['a' * 64],
               {'digest': 'a' * 64}]
        for index, value in enumerate(bad):
            with self.subTest(index=index):
                run = self.start()
                kind = 'partial' if index % 2 else 'final'
                run.send_raw({'epoch': run.epoch, 'type': kind, 'text': NEIGHBOR_PHRASES[0], 'reference': value})
                done = run.reply()
                run.finish()
                self.assertEqual(done['state'], 'error', done)
                self.assertEqual(run.helper.frames_of('observe'), [])
                self.assertEqual(run.acts(), [])
                self.assert_contract(run)

    # ------------------------------------------------------------ partials
    def test_real_partials_preview_a_target_frame(self):
        food = self.element(FOOD_AMOUNT)['frame']
        with self.subTest('row only'):
            run = self.start()
            run.send('partial', '두 번째 줄')
            preview = run.reply()
            run.finish()
            self.assertEqual((preview['state'], preview.get('row'), preview.get('target_frame')),
                             ('preview', 2, food), preview)
        with self.subTest('full amount, then corrected amount'):
            run = self.start()
            run.send('partial', '두 번째 줄 금액을 3만 원')
            first = run.reply()
            run.send('partial', '두 번째 줄 금액을 3만 원… 아니, 5만 원')
            second = run.reply()
            run.finish()
            self.assertEqual((first.get('target_frame'), first.get('amount')), (food, 30000), first)
            self.assertEqual((second.get('target_frame'), second.get('amount')), (food, 50000), second)
            self.assertFalse(any(r['state'] == 'confirm' for r in run.replies))
        with self.subTest('named target, then the one next to it'):
            run = self.start()
            run.send('partial', '굵게 버튼이 어디야')
            preview = run.reply()
            run.send('final', '그거 아니고 옆에 거')
            done = run.reply()
            run.finish()
            self.assertEqual(preview.get('target_frame'), BOLD_FRAME, preview)
            self.assertEqual((done['state'], done.get('target_frame')), ('located', ITALIC_FRAME), done)
        for run in self.runs:
            self.assertEqual(run.acts(), [])
            self.assert_contract(run)
        self.assertEqual(self.ledger()['inputs'], [])

    # ------------------------------------------------------------ the amount directive
    def test_corrected_amount_card_then_exactly_one_50000_and_no_submit(self):
        for utterance in (AMOUNT_CORRECTED, AMOUNT_CORRECTED_SHORT):
            with self.subTest(utterance=len(utterance)):
                self.scene.ledger.reset()
                run = self.start()
                run.send('partial', '두 번째 줄')
                self.assertEqual(run.reply()['state'], 'preview')
                # The first preview yields the lease at once, before the person's final.
                self.assertEqual([f['type'] for f in run.helper.frames], ['ping', 'observe', 'release_targets'])
                self.assertFalse(run.helper.leased)
                card = self.card(run, utterance)
                # The final re-pins only for its own fresh look, then yields again for the card.
                self.assertEqual([f['type'] for f in run.helper.frames[3:]], ['observe', 'release_targets'])
                self.assertFalse(run.helper.leased)
                self.assertEqual((card.get('kind'), card.get('amount'), card.get('previous'), card.get('row')),
                                 ('set_amount', 50000, 18000, 2))
                self.assertEqual(card.get('target_frame'), self.element(FOOD_AMOUNT)['frame'])
                self.assertEqual(self.ledger()['inputs'], [])
                run.send('confirm', token=card['token'])
                done = run.reply()
                self.assertEqual(run.finish(), 0)
                self.assertEqual((done['state'], done['reason'], done.get('amount')),
                                 ('verified', 'value_matched', 50000))
                inputs = self.ledger()['inputs']
                self.assertEqual([(r['key'], r['value']) for r in inputs], [('food', '50000')])
                self.assertEqual(self.ledger()['submissions'], [])
                acts = run.acts()
                self.assertEqual(len(acts), 1)
                self.assertEqual(acts[0]['action'], {'name': 'set_value', 'value': '50000',
                                                     'element_index': self.element(FOOD_AMOUNT)['index']})
                self.assertFalse(any('30000' in raw for raw in run.helper.raw))
                self.assert_contract(run)
                self.assert_private(run, [utterance, '3만', '5만', '식비', '제출하지', '30000', '50000',
                                          '18000'])

    def test_outcome_does_not_depend_on_which_partials_were_previewed(self):
        run = self.start()
        run.send('partial', '두 번째 줄')
        run.send('partial', '두 번째 줄 금액을 3만 원')
        run.send('final', AMOUNT_CORRECTED)
        replies = [run.reply()]
        while replies[-1]['state'] == 'preview':
            replies.append(run.reply())
        card = replies[-1]
        self.assertEqual((card['state'], card.get('amount'), card.get('row')), ('confirm', 50000, 2), card)
        self.assertEqual(run.acts(), [])
        run.send('confirm', token=card['token'])
        self.assertEqual(run.reply()['state'], 'verified')
        run.finish()
        self.assertEqual([(r['key'], r['value']) for r in self.ledger()['inputs']], [('food', '50000')])
        self.assert_contract(run)

    def test_explicit_second_row_submit_is_a_new_directive_with_its_own_card(self):
        first = self.start(bundle=SIMULATED_SAFARI)
        token = self.card(first)['token']
        first.send('confirm', token=token)
        self.assertEqual(first.reply()['state'], 'verified')
        first.finish()
        second = self.start(bundle=SIMULATED_SAFARI)
        self.assertNotEqual(second.epoch, first.epoch)
        second.send('final', '두 번째 줄 제출해')
        card = second.reply()
        self.assertEqual(self.ledger()['submissions'], [], 'speech alone must never submit')
        self.assertEqual((card['state'], card.get('kind'), card.get('amount'), card.get('row')),
                         ('confirm', 'submit', 50000, 2), card)
        self.assertNotEqual(card['token'], token)
        second.send('confirm', token=card['token'])
        done = second.reply()
        second.finish()
        self.assertIn(done['state'], ('verified', 'dispatched'))
        submissions = self.ledger()['submissions']
        self.assertEqual([(s['key'], s['value'], s['attempt']) for s in submissions], [('food', '50000', 1)])
        self.assertEqual([a['action']['name'] for a in second.acts()], ['click'])
        self.assert_contract(second)

    # ------------------------------------------------------------ invalidation
    def test_change_after_the_card_invalidates_it(self):
        run = self.start()
        card = self.card(run)
        self.scene.ledger.control('set_value', key='food', value='20000')
        run.send('confirm', token=card['token'])
        done = run.reply()
        run.finish()
        self.assertEqual((done['state'], done['reason']), ('error', 'target_changed'))
        self.assertEqual(run.acts(), [])
        self.assertEqual(self.ledger()['inputs'], [])
        self.assert_contract(run)

    def test_change_after_approval_is_refused_by_the_helper_and_never_retried(self):
        run = self.start()
        card = self.card(run)
        run.helper.before_act = lambda h: h.scene.ledger.control('set_value', key='food', value='20000') and None
        run.send('confirm', token=card['token'])
        done = run.reply()
        run.send('confirm', token=card['token'])
        run.finish()
        self.assertEqual(done['state'], 'error')
        self.assertEqual(len(run.acts()), 1)
        self.assertEqual(self.ledger()['inputs'], [])
        self.assertFalse(any(r['state'] in ('verified', 'dispatched') for r in run.replies))
        self.assert_contract(run)

    def test_unknown_or_lost_dispatch_is_reported_once_and_never_repeated(self):
        for mode in ('unknown_effect', 'disconnect'):
            with self.subTest(mode):
                self.scene.ledger.reset()
                run = self.start()
                card = self.card(run)
                if mode == 'unknown_effect':
                    run.helper.after_act_reply = {'type': 'error', 'error': 'input_unconfirmed', 'effect': 'unknown'}
                else:
                    run.helper.before_act = lambda h: 'disconnect'
                run.send('confirm', token=card['token'])
                done = run.reply()
                run.send('confirm', token=card['token'])
                run.send('final', AMOUNT_CORRECTED)
                run.finish()
                self.assertEqual((done['state'], done['reason']), ('unknown', 'dispatch_unknown'))
                self.assertEqual(len(run.acts()), 1)
                # Nothing after a lost reply: no re-observe, no second act, no reconnect.
                self.assertEqual(run.helper.frames[-1]['type'], 'act' if mode == 'disconnect' else 'release_targets')
                self.assertEqual(len(self.ledger()['inputs']), 1 if mode == 'unknown_effect' else 0)
                self.assertEqual(run.helper.violations, [])

    def test_stale_token_or_epoch_never_releases_input(self):
        for case in ('token', 'epoch', 'confirm_without_card'):
            with self.subTest(case):
                run = self.start()
                if case == 'confirm_without_card':
                    run.send('confirm', token=secrets.token_hex(16))
                else:
                    card = self.card(run)
                    if case == 'token':
                        run.send('confirm', token=secrets.token_hex(16))
                    else:
                        run.send('confirm', token=card['token'], epoch=secrets.token_hex(16))
                done = run.reply()
                run.finish()
                self.assertEqual(done['state'], 'error')
                self.assertIn(done['reason'], ('token_invalid', 'epoch_mismatch'))
                self.assertEqual(run.acts(), [])
                self.assert_contract(run)
        self.assertEqual(self.ledger()['inputs'], [])

    def test_observation_for_another_process_is_refused(self):
        run = self.start(pid=PID + 1)
        run.send('final', AMOUNT_CORRECTED)
        done = run.reply()
        run.finish()
        self.assertEqual((done['state'], done['reason']), ('error', 'target_changed'))
        self.assertEqual(run.acts(), [])
        self.assert_contract(run)

    def test_locked_session_never_reaches_the_helper(self):
        run = self.start(verdict='session_locked')
        done = run.reply()
        self.assertEqual(run.finish(), 1)
        self.assertEqual((done['state'], done['reason']), ('error', 'session_locked'))
        self.assertEqual(run.helper.frames, [])

    def test_no_target_lease_is_held_while_a_card_awaits_approval(self):
        run = self.start()
        card = self.card(run)
        self.assertFalse(run.helper.leased, 'the app stays leased while a person decides')
        run.send('confirm', token=card['token'])
        done = run.reply()
        run.finish()
        self.assertEqual(done['state'], 'verified')
        self.assertEqual(len(run.acts()), 1)
        self.assert_contract(run)


if __name__ == '__main__':
    unittest.main()
