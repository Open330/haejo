"""Haejo Live read-only locate follow-ups: corrections never wander, refusals say why.

A corrected relative locate ("아니, 오른쪽 거") points back at something found
before, so it needs this turn's named anchor or a verified reference from the
previous locate; fresh focus or pointer never stands in for it. A held locate
names one fixed reason only when the real selector supplied it; previews stay
neutral and writes keep their generic refusal. Synthetic snapshots only.
"""
import unittest
from unittest import mock

from haejo import live_runtime as lr
from haejo import live_screen

try:
    from tests.test_live_runtime import (EPOCH, FakeDriver, Pipes, SessionHarness, binding, req,
                                         select_by_identifier, two_rows)
except ImportError:
    from test_live_runtime import (EPOCH, FakeDriver, Pipes, SessionHarness, binding, req,
                                   select_by_identifier, two_rows)

# Every reason a locate can now be held or previewed with; the menu maps each one.
LOCATE_REASONS = {'target_not_found', 'target_ambiguous', 'rows_ambiguous', 'row_out_of_range',
                  'snapshot_incomplete', 'not_visible', 'no_reference', 'pointer_focus_conflict',
                  'reference_stale'}
CORRECTIONS = ('아니, 오른쪽 거', '그거 말고 옆에 거')


class PointerDriver(FakeDriver):
    """The helper's snapshot with a pointer inside the window."""
    def __init__(self, items, pointer, **kw):
        super().__init__(items, **kw)
        self.pointer = pointer

    def observe(self, target, **kwargs):
        reply = super().observe(target, **kwargs)
        reply['live']['pointer'] = list(self.pointer)
        return reply


class ContinuityHarness(SessionHarness):
    def setUp(self):
        super().setUp()
        from haejo.live_intent import classify
        self.real = dict(classify=classify, select=live_screen.select)

    def fresh_pipes(self):
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)

    def run_text(self, driver, text, reference=None, *, kind='final', **kw):
        """One directive with one request; its first reply."""
        message = req(kind, text)
        if reference is not None:
            message['reference'] = reference
        self.fresh_pipes()
        self.pipes.write(message)
        self.session(driver, **{**self.real, **kw}).run()
        return self.pipes.replies()[0]

    def turn(self, driver, *messages, **kw):
        """Several requests handled by one session (one spoken turn); every reply."""
        self.fresh_pipes()
        s = self.session(driver, **{**self.real, **kw})
        for kind, text, reference in messages:
            message = req(kind, text)
            if reference is not None:
                message['reference'] = reference
            s._handle(message)
        return s, self.pipes.replies()

    def assert_neutral(self, reply, state, reason):
        self.assertEqual((reply['state'], reply['reason']), (state, reason))
        for key in ('label', 'target_frame', 'window_frame', 'reference', 'row', 'amount', 'previous'):
            self.assertNotIn(key, reply)


def unnamed_save_rows():
    """two_rows() where 저장 has no identifier, so locating it hands on no reference."""
    items = two_rows()
    items[4]['identifier'] = ''
    return items


def focus(driver, index):
    for it in driver.items:
        it['focused'] = it['index'] == index


class CorrectedRelativeTests(ContinuityHarness):
    def test_unreferenced_locate_then_correction_does_not_wander_to_focus(self):
        """R1 bug: 저장 has no id, so "아니, 오른쪽 거" went right of whatever had focus."""
        for words in CORRECTIONS:
            with self.subTest(words=words):
                driver = FakeDriver(unnamed_save_rows())
                located = self.run_text(driver, '저장 버튼 어디야')
                self.assertEqual((located['state'], located['label']), ('located', '저장'))
                self.assertNotIn('reference', located)
                focus(driver, 1)                    # 교통비 금액, whose right neighbour is 제출
                before = len(driver.calls)
                final = self.run_text(driver, words, located.get('reference'))
                self.assertEqual(final['kind'], 'locate')
                self.assert_neutral({k: v for k, v in final.items() if k not in ('epoch', 'kind')},
                                    'held', 'no_reference')
                partial = self.run_text(driver, words, kind='partial')
                self.assert_neutral({k: v for k, v in partial.items() if k != 'epoch'},
                                    'preview', 'target_not_found')
                # Refused before any observation or selection; nothing written.
                self.assertEqual(driver.calls[before:], [])
                self.assertEqual(driver.acts(), [])

    def test_refused_before_observation_and_selection(self):
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        with mock.patch.object(live_screen, 'resolve', wraps=live_screen.resolve) as resolve:
            reply = self.run_text(driver, '아니, 오른쪽 거')
            self.assertEqual(reply['reason'], 'no_reference')
            self.assertEqual(resolve.call_count, 0)
            self.assertEqual(driver.observes(), [])
            reply = self.run_text(driver, '오른쪽 거')        # uncorrected: one observation, one selection
            self.assertEqual((reply['state'], reply['label']), ('located', '제출'))
            self.assertEqual(resolve.call_count, 1)
            self.assertEqual(len(driver.observes()), 1)

    def test_unknown_or_expired_reference_is_stale_never_focus(self):
        driver = FakeDriver(two_rows())
        expired = self.run_text(driver, '식비 금액 어디야?')['reference']
        driver.items[2]['value'] = '900'             # the located field changed since
        focus(driver, 1)
        for name, reference in (('unknown', 'c' * 64), ('expired', expired)):
            for words in CORRECTIONS + ('오른쪽 거',):
                with self.subTest(name=name, words=words):
                    final = self.run_text(driver, words, reference)
                    self.assertEqual((final['state'], final['reason'], final['kind']),
                                     ('held', 'reference_stale', 'locate'))
                    self.assertNotIn('target_frame', final)
                    partial = self.run_text(driver, words, reference, kind='partial')
                    self.assert_neutral({k: v for k, v in partial.items() if k != 'epoch'},
                                        'preview', 'target_not_found')
        self.assertEqual(driver.acts(), [])

    def test_verified_reference_wins_over_focus(self):
        driver = FakeDriver(two_rows())
        reference = self.run_text(driver, '식비 금액 어디야?')['reference']
        for it in driver.items:                      # next directive: new bindings
            if it['binding']:
                it['binding'] = binding(500 + it['index'])
        focus(driver, 6)                             # 저장, whose right neighbour is 닫기
        for kind, state in (('final', 'located'), ('partial', 'preview')):
            with self.subTest(kind=kind):
                reply = self.run_text(driver, '아니, 오른쪽 거', reference, kind=kind)
                self.assertEqual((reply['state'], reply['label']), (state, '제출'))
                self.assertEqual(reply['target_frame'], [300.0, 200.0, 120.0, 24.0])
                self.assertNotIn('reference', reply)     # single hop
        self.assertEqual(driver.acts(), [])

    def test_same_turn_named_anchor_without_identifier(self):
        """A named anchor from this turn is enough, even with no id and focus elsewhere."""
        driver = FakeDriver(unnamed_save_rows())
        focus(driver, 1)
        s, out = self.turn(driver, ('partial', '저장 버튼 찾아줘', None),
                           ('partial', '아니, 오른쪽 거', None), ('final', '아니, 오른쪽 거', None))
        self.assertEqual([(r['state'], r.get('label')) for r in out],
                         [('preview', '저장'), ('preview', '닫기'), ('located', '닫기')])
        self.assertNotIn('reference', out[-1])
        self.assertEqual(driver.acts(), [])

    def test_same_turn_anchor_that_moved_is_stale_not_focus(self):
        driver = FakeDriver(unnamed_save_rows())
        focus(driver, 1)
        self.fresh_pipes()
        s = self.session(driver, **self.real)
        s._handle(req('partial', '저장 버튼 찾아줘'))
        self.assertEqual(s.anchor.label, '저장')
        driver.items[4]['frame'] = [100, 340, 120, 24]  # 저장 moved before the final
        s._handle(req('final', '아니, 오른쪽 거'))
        final = self.pipes.replies()[-1]
        self.assertEqual((final['state'], final['reason']), ('held', 'reference_stale'))
        self.assertNotIn('target_frame', final)

    def test_corrected_flag_survives_partials(self):
        seen = []
        def spy(snapshot, intent, *, anchor=None, pointer=None):
            seen.append((intent.corrected, intent.relative, anchor is not None))
            return live_screen.select(snapshot, intent, anchor=anchor, pointer=pointer)
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        s, out = self.turn(driver, ('partial', '저장 버튼 찾아줘', None), ('partial', '아니, 오른쪽 거', None),
                           ('partial', '오른쪽 거', None), select=spy)
        self.assertEqual(seen, [(False, False, False), (True, True, True), (False, True, True)])
        self.assertEqual([r.get('label') for r in out], ['저장', '닫기', '닫기'])

    def test_uncorrected_relative_still_uses_fresh_focus_or_pointer(self):
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        for kind, state in (('final', 'located'), ('partial', 'preview')):
            reply = self.run_text(driver, '오른쪽 거', kind=kind)
            self.assertEqual((reply['state'], reply['label']), (state, '제출'))
        pointed = PointerDriver(two_rows(), (150, 312))     # on 저장
        reply = self.run_text(pointed, '옆에 거')
        self.assertEqual((reply['state'], reply['label']), ('located', '닫기'))
        held = self.run_text(pointed, '아니, 오른쪽 거')     # the pointer never answers a correction
        self.assertEqual((held['state'], held['reason']), ('held', 'no_reference'))
        self.assertEqual(driver.acts() + pointed.acts(), [])

    def test_named_and_row_reads_unchanged(self):
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        named = self.run_text(driver, '저장 버튼 어디야', 'c' * 64)
        self.assertEqual((named['state'], named['label']), ('located', '저장'))
        self.assertTrue(lr.BINDING_RE.fullmatch(named['reference']))
        row = self.run_text(driver, '2번 행 어디야')
        self.assertEqual((row['state'], row['row'], row['label']), ('located', 2, '식비 금액'))
        deictic = self.run_text(driver, '이거 어디야')
        self.assertEqual((deictic['state'], deictic['label']), ('located', '교통비 금액'))
        self.assertEqual(driver.acts(), [])


class PreviewAnchorTests(ContinuityHarness):
    """This turn's preview anchor never outlives the partial that named it.

    Each case is one session driven partial by partial and then final, by
    calling ``_preview`` and ``_final`` directly, so no partial is coalesced
    away. In two_rows() 저장's right neighbour is 닫기, 식비 금액's is its 제출
    and 교통비 금액 (focused here) has its own 제출 to the right.
    """
    def setUp(self):
        super().setUp()
        self.ticks = 0.0

    def clock(self):
        self.ticks += 5.0           # past the preview cache: every partial reads once
        return self.ticks

    def walk(self, driver, partials, final, reference=None, *, between=None):
        """(session, preview replies, final reply) for partials then one final."""
        self.fresh_pipes()
        s = self.session(driver, clock=self.clock, **self.real)
        for number, text in enumerate(partials):
            if between:
                between(number, driver)
            s._preview(text, reference)
        s._final(final, reference)
        out = self.pipes.replies()
        self.assertEqual(driver.acts(), [])
        return s, out[:-1], out[-1]

    def located(self, reply, label):
        self.assertEqual((reply['state'], reply['kind'], reply.get('label')), ('located', 'locate', label), reply)
        self.assertNotIn('reference', reply)                 # a relative result never chains

    def held(self, reply, reason):
        self.assertEqual((reply['state'], reply['reason'], reply['kind']), ('held', reason, 'locate'), reply)
        for key in ('label', 'target_frame', 'window_frame', 'reference'):
            self.assertNotIn(key, reply)

    def references(self):
        driver = FakeDriver(two_rows())
        save = self.run_text(driver, '저장 버튼 어디야')['reference']
        food = self.run_text(driver, '식비 금액 어디야?')['reference']
        self.assertTrue(save and food and save != food)
        return save, food

    def test_uncorrected_same_turn_name_still_wins_over_reference(self):
        _, food = self.references()
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        s, previews, final = self.walk(driver, ['저장 버튼 찾아줘'], '오른쪽 거', food)
        self.assertEqual([r.get('label') for r in previews], ['저장'])
        self.located(final, '닫기')

    def test_uncorrected_standalone_uses_fresh_focus(self):
        _, food = self.references()
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        final = self.walk(driver, [], '오른쪽 거')[2]
        self.located(final, '제출')
        self.assertEqual(final['target_frame'], [300.0, 100.0, 120.0, 24.0])    # right of focus
        # With only the previous reference, that reference (식비 금액) decides.
        self.assertEqual(self.walk(driver, [], '오른쪽 거', food)[2]['target_frame'], [300.0, 200.0, 120.0, 24.0])

    def test_correction_takes_the_previous_reference_over_this_turns_anchor(self):
        _, food = self.references()
        for partials in (['저장 버튼 찾아줘'], ['저장 버튼 찾아줘', '아니, 오른쪽 거'], ['1번 행 어디야']):
            with self.subTest(partials=partials):
                driver = FakeDriver(two_rows())
                focus(driver, 6)
                s, previews, final = self.walk(driver, partials, '아니, 오른쪽 거', food)
                self.located(final, '제출')
                self.assertEqual(final['target_frame'], [300.0, 200.0, 120.0, 24.0])   # 식비's 제출
                if len(previews) == 2:      # the corrected preview already says the same
                    self.assertEqual(previews[1]['target_frame'], [300.0, 200.0, 120.0, 24.0])

    def test_correction_with_a_stale_reference_is_refused_despite_a_valid_anchor(self):
        _, food = self.references()
        for name, reference in (('unknown', 'c' * 64), ('expired', food)):
            with self.subTest(name=name):
                driver = FakeDriver(two_rows())
                if name == 'expired':
                    driver.items[2]['value'] = '900'          # 식비 금액 changed since it was found
                focus(driver, 1)
                s, previews, final = self.walk(driver, ['저장 버튼 찾아줘', '아니, 오른쪽 거'],
                                               '아니, 오른쪽 거', reference)
                self.assertEqual([(r['reason'], r.get('label')) for r in previews],
                                 [('target_preview', '저장'), ('target_not_found', None)])
                self.assertEqual(s.anchor.label, '저장')       # still valid, and still not used
                self.held(final, 'reference_stale')

    def test_correction_without_reference_uses_a_valid_named_or_row_anchor(self):
        for partials, frame in ((['저장 버튼 찾아줘'], [300.0, 300.0, 120.0, 24.0]),
                                (['2번 행 어디야'], [300.0, 200.0, 120.0, 24.0])):
            with self.subTest(partials=partials):
                driver = FakeDriver(two_rows())
                focus(driver, 1)
                final = self.walk(driver, partials, '아니, 오른쪽 거')[2]
                self.assertEqual((final['state'], final['target_frame']), ('located', frame))

    def test_a_later_partial_that_names_nothing_drops_the_anchor(self):
        cases = {'blank': '', 'listening': '어', 'stop': '멈춰', 'undo': '되돌려 줘',
                 'deictic': '이거 어디야', 'not_found': '없는버튼 어디야', 'ambiguous': '제출 버튼 어디야',
                 'alias_only': '식비 칸이 어디야'}
        for name, text in cases.items():
            for final_text, check in (('아니, 오른쪽 거', lambda r: self.held(r, 'no_reference')),
                                      ('오른쪽 거', lambda r: self.assertEqual(
                                          r['target_frame'], [300.0, 100.0, 120.0, 24.0]))):   # right of focus
                with self.subTest(name=name, final=final_text):
                    driver = FakeDriver(two_rows())
                    focus(driver, 1)
                    s, previews, final = self.walk(driver, ['저장 버튼 찾아줘', text], final_text)
                    self.assertEqual(previews[0]['label'], '저장')
                    self.assertIsNone(s.anchor)
                    self.assertNotEqual(final.get('target_frame'), [300.0, 300.0, 120.0, 24.0])  # never 닫기
                    check(final)

    def test_an_unreadable_preview_drops_the_anchor(self):
        def unreadable(number, driver):
            driver.live = number != 1                       # the second partial's read fails
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        s, previews, final = self.walk(driver, ['저장 버튼 찾아줘', '취소 버튼 찾아줘'], '아니, 오른쪽 거',
                                       between=unreadable)
        self.assertEqual([r['reason'] for r in previews], ['target_preview', 'live_unsupported'])
        self.held(final, 'no_reference')

    def test_a_newer_name_replaces_the_anchor(self):
        driver = FakeDriver(two_rows())
        focus(driver, 6)
        s, previews, final = self.walk(driver, ['저장 버튼 찾아줘', '교통비 금액 어디야'], '아니, 오른쪽 거')
        self.assertEqual([r['label'] for r in previews], ['저장', '교통비 금액'])
        self.assertEqual(final['target_frame'], [300.0, 100.0, 120.0, 24.0])

    def test_relative_previews_keep_but_never_move_the_anchor(self):
        driver = FakeDriver(two_rows())
        focus(driver, 1)
        s, previews, final = self.walk(driver, ['저장 버튼 찾아줘', '아니, 오른쪽 거', '오른쪽 거'], '오른쪽 거')
        self.assertEqual([r['label'] for r in previews], ['저장', '닫기', '닫기'])
        self.assertEqual(s.anchor.label, '저장')
        self.located(final, '닫기')

    def test_an_anchor_that_moved_is_refused_not_replaced_by_focus(self):
        def move(number, driver):
            if number == 1:
                driver.items[4]['frame'] = [100, 340, 120, 24]      # 저장 moved after it was shown
        for final_text in ('오른쪽 거', '아니, 오른쪽 거'):
            with self.subTest(final=final_text):
                driver = FakeDriver(two_rows())
                focus(driver, 1)
                s, previews, final = self.walk(driver, ['저장 버튼 찾아줘', '오른쪽 거'], final_text, between=move)
                self.assertEqual([r['reason'] for r in previews], ['target_preview', 'target_not_found'])
                self.held(final, 'reference_stale')

    def test_no_extra_observation(self):
        driver = FakeDriver(two_rows())
        self.walk(driver, ['저장 버튼 찾아줘', '아니, 오른쪽 거'], '아니, 오른쪽 거')
        self.assertEqual(len(driver.observes()), 3)              # one per partial, one for the final


class LocateReasonTests(ContinuityHarness):
    def held(self, driver, text, **kw):
        reply = self.run_text(driver, text, **kw)
        self.assertEqual(reply['state'], 'held', reply)
        self.assertNotIn('target_frame', reply)
        self.assertIn(reply['reason'], LOCATE_REASONS)
        return reply['reason']

    def test_real_selector_reasons_are_mapped(self):
        offscreen = two_rows() + [{'index': 9, 'role': 'AXButton', 'label': '도움말', 'identifier': 'help',
                                   'frame': [100, 900, 120, 24], 'focused': False, 'enabled': True,
                                   'binding': '', 'value': ''}]
        same_row = two_rows()
        same_row[2]['frame'] = [100, 105, 120, 24]
        cases = [
            ('ambiguous', FakeDriver(two_rows()), '제출 버튼 어디야', 'target_ambiguous'),
            ('not_visible', FakeDriver(offscreen), '도움말 버튼 어디야', 'not_visible'),
            ('no_reference', FakeDriver(two_rows()), '오른쪽 거', 'no_reference'),
            ('incomplete', FakeDriver(two_rows(), complete=False), '오른쪽 거', 'snapshot_incomplete'),
            ('row_out_of_range', FakeDriver(two_rows()), '5번 행 어디야', 'row_out_of_range'),
            ('rows_ambiguous', FakeDriver(same_row), '2번 행 어디야', 'rows_ambiguous'),
            ('pointer_focus', PointerDriver(two_rows(), (150, 312)), '이거 어디야', 'pointer_focus_conflict'),
            ('not_found', FakeDriver(two_rows()), '없는버튼 어디야', 'target_not_found'),
        ]
        for name, driver, text, expected in cases:
            with self.subTest(name=name):
                if name == 'pointer_focus':
                    focus(driver, 1)
                self.assertEqual(self.held(driver, text), expected)
                self.assertEqual(driver.acts(), [])

    def test_raw_screen_codes_never_reach_the_menu(self):
        driver = FakeDriver(two_rows())
        for code in ('malformed_snapshot', 'unsupported_intent', 'no_query', 'pointer_conflict',
                     'not_found', 'weird code ‮', None, 7):
            with self.subTest(code=code), \
                    mock.patch.object(live_screen, 'resolve', return_value=(None, code)):
                self.assertEqual(self.held(driver, '저장 버튼 어디야'), 'target_not_found')

    def test_injected_selector_keeps_the_generic_reason(self):
        def wrapped(snapshot, intent, *, anchor=None, pointer=None):
            return live_screen.select(snapshot, intent, anchor=anchor, pointer=pointer)
        for select in (wrapped, select_by_identifier):
            with self.subTest(select=select.__name__):
                self.assertEqual(self.held(FakeDriver(two_rows()), '제출 버튼 어디야', select=select),
                                 'target_not_found')

    def test_identity_recheck_failure_is_generic(self):
        def lying(snapshot, intent, *, anchor=None, pointer=None):
            candidate, _ = real_resolve(snapshot, intent, anchor=anchor, pointer=pointer)
            return candidate.__class__(**{**candidate.__dict__, 'binding': binding(999)}), 'located'
        real_resolve = live_screen.resolve
        with mock.patch.object(live_screen, 'resolve', side_effect=lying):
            self.assertEqual(self.held(FakeDriver(two_rows()), '저장 버튼 어디야'), 'target_not_found')
        with mock.patch.object(live_screen, 'resolve', side_effect=RuntimeError('raw detail')):
            self.assertEqual(self.held(FakeDriver(two_rows()), '저장 버튼 어디야'), 'target_not_found')

    def test_previews_stay_neutral_on_refusal(self):
        for text in ('제출 버튼 어디야', '5번 행 어디야', '오른쪽 거'):
            with self.subTest(text=text):
                reply = self.run_text(FakeDriver(two_rows()), text, kind='partial')
                self.assert_neutral({k: v for k, v in reply.items() if k != 'epoch'},
                                    'preview', 'target_not_found')

    def test_writes_and_submits_keep_the_generic_refusal(self):
        for text in ('5번 행 금액을 3000원으로', '5번 행 제출해줘'):
            with self.subTest(text=text):
                driver = FakeDriver(two_rows())
                reply = self.run_text(driver, text)
                self.assertEqual((reply['state'], reply['reason']), ('held', 'target_not_found'))
                self.assertEqual(driver.acts(), [])

    def test_one_selection_per_final(self):
        with mock.patch.object(live_screen, 'resolve', wraps=live_screen.resolve) as resolve:
            self.held(FakeDriver(two_rows()), '제출 버튼 어디야')
            self.assertEqual(resolve.call_count, 1)

    def test_every_reason_is_a_reply_code(self):
        for reason in LOCATE_REASONS | set(lr.LiveSession._LOCATE_REASONS.values()):
            self.assertEqual(lr.make_reply(EPOCH, 'held', reason)['reason'], reason)
        self.assertLessEqual(set(lr.LiveSession._LOCATE_REASONS.values()), LOCATE_REASONS)


if __name__ == '__main__':
    unittest.main()
