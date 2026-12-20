"""Haejo Live read-only screen survey: grammar, counting/numbering, closed frame, session.

Python only, synthetic snapshots and injected fakes: no helper, launcher, app,
screen, AX or audio. Nothing here acts; every session test asserts that.
"""
import json
import os
import random
import unittest

from haejo import live_runtime as lr
from haejo import live_screen as screen
from haejo import live_survey as wire
from haejo.live_intent import LiveIntent, classify

try:
    from tests.test_live_runtime import ARGS, EPOCH, Pipes, binding, req
except ImportError:
    from test_live_runtime import ARGS, EPOCH, Pipes, binding, req

WINDOW = [0, 0, 800, 600]
ROLES = ('button', 'link', 'search', 'text', 'checkbox', 'radio', 'popup')


def el(index, role, label, x, y, *, w=60, h=22, enabled=True, identifier=''):
    return {'index': index, 'role': role, 'label': label, 'identifier': identifier, 'frame': [x, y, w, h],
            'focused': False, 'enabled': enabled, 'binding': binding(index + 1), 'value': ''}


def snap(items, *, complete=True, window=WINDOW):
    return {'epoch': EPOCH, 'pid': ARGS.pid, 'window_id': ARGS.window_id, 'window_frame': list(window),
            'complete': complete, 'items': json.loads(json.dumps(items))}


def every_kind():
    """One line per kind; the search field is also a text field."""
    return [el(1, 'AXButton', '저장', 20, 20), el(2, 'AXButton', '취소', 100, 20),
            el(3, 'AXLink', '도움말', 20, 60), el(4, 'AXSearchField', '검색', 20, 100, w=200),
            el(5, 'AXTextField', '메모', 20, 140, w=200), el(6, 'AXCheckBox', '동의', 20, 180),
            el(7, 'AXRadioButton', '카드', 20, 220), el(8, 'AXRadioButton', '현금', 100, 220),
            el(9, 'AXPopUpButton', '분류', 20, 260), el(10, 'AXStaticText', '제목', 20, 300)]


def buttons(n, *, per_line=4):
    return [el(i, 'AXButton', f'b{i}', 20 + (i % per_line) * 90, 20 + (i // per_line) * 40) for i in range(n)]


# ---------------------------------------------------------------- grammar
class GrammarTests(unittest.TestCase):
    def test_summaries(self):
        for text in ['이 화면에 뭐가 있어?', '화면에 뭐 있어', '여기 뭐가 있어?', '여기에 뭐가 있나요', '이 창에는 뭐가 있어요',
                     "what's on this screen?", 'What is on the screen?', 'whats on screen', "what’s on this window"]:
            with self.subTest(text=text):
                self.assertEqual(classify(text, final=True), LiveIntent('survey'))

    def test_marks_for_one_kind(self):
        cases = {'버튼에 번호 붙여 줘': 'button', '링크 번호 보여 줘': 'link', '검색창에 번호 붙여 줘': 'search',
                 '체크박스마다 번호 매겨 주세요': 'checkbox', '라디오 버튼에 번호를 달아 줘': 'radio',
                 '드롭다운에 번호 붙여줘': 'popup', '입력창에 번호 보여 줘': 'text',
                 'number the buttons': 'button', 'show numbers on links': 'link', 'Number all the checkboxes.': 'checkbox',
                 'show the numbers for the search fields please': 'search', 'number the text fields': 'text',
                 'number the radio buttons': 'radio', 'number the dropdowns': 'popup'}
        for text, role in cases.items():
            with self.subTest(text=text):
                self.assertEqual(classify(text, final=True), LiveIntent('survey', role=role))

    def test_never_from_a_partial(self):
        for text in ['이 화면에 뭐가 있어?', '버튼에 번호 붙여 줘', 'number the buttons']:
            with self.subTest(text=text):
                intent = classify(text, final=False)
                self.assertNotEqual(intent.kind, 'survey')
                self.assertEqual((intent.kind, intent.reason), ('hold', 'partial'))

    def test_anything_more_holds(self):
        for text in ['"버튼"에 번호 붙여 줘', '버튼에 번호 붙이지 마', '버튼에 번호 붙여 주고 제출해 줘', '이 화면에 뭐가 있어 그리고 저장 눌러',
                     '아니 버튼에 번호 붙여 줘', '버튼 3개에 번호 붙여 줘', 'number the buttons and click save',
                     "don't number the buttons", 'number the "buttons"', '화면에 뭐가 없어', '번호 붙여 줘',
                     'number them', 'what is on the screen and submit']:
            with self.subTest(text=text):
                self.assertNotEqual(classify(text, final=True).kind, 'survey')

    def test_number_without_its_kind_is_never_a_target(self):
        for text in ['2번 어디야', '3번 보여 줘', 'where is number 2', 'show number 4', 'highlight no 5']:
            with self.subTest(text=text):
                intent = classify(text, final=True)
                self.assertEqual((intent.kind, intent.reason), ('hold', 'number_without_role'))
                self.assertIsNone(intent.ordinal)

    def test_role_lookup_unchanged(self):
        intent = classify('두 번째 버튼 찾아 줘', final=True)
        self.assertEqual((intent.kind, intent.role, intent.ordinal), ('locate', 'button', 2))

    def test_intent_shape_is_closed(self):
        LiveIntent('survey')
        LiveIntent('survey', role='popup')
        for extra in [dict(query='x'), dict(row=1), dict(amount=1), dict(ordinal=2), dict(position='last'),
                      dict(role_label='x'), dict(scroll='down'), dict(spoken='x'), dict(deictic=True),
                      dict(relative=True), dict(reason='x'), dict(role='menu')]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                LiveIntent('survey', **extra)


# ---------------------------------------------------------------- counting and numbering
class SurveyTests(unittest.TestCase):
    def test_counts_every_kind(self):
        result, reason = screen.survey(snap(every_kind()))
        self.assertEqual(reason, 'survey_counted')
        self.assertEqual(dict(result.counts), {'button': 2, 'link': 1, 'search': 1, 'text': 2, 'checkbox': 1,
                                               'radio': 2, 'popup': 1})
        self.assertEqual(result.ordered, ROLES)
        self.assertEqual((result.window_frame, result.mark_kind, result.marks), (tuple(WINDOW), '', ()))

    def test_marks_each_kind_in_reading_order(self):
        expected = {'button': ((1, 20, 20, 60, 22), (2, 100, 20, 60, 22)), 'radio': ((1, 20, 220, 60, 22),
                    (2, 100, 220, 60, 22)), 'text': ((1, 20, 100, 200, 22), (2, 20, 140, 200, 22))}
        for role in ROLES:
            with self.subTest(role=role):
                result, reason = screen.survey(snap(every_kind()), role)
                self.assertEqual((reason, result.mark_kind), ('survey_marked', role))
                if role in expected:
                    self.assertEqual(result.marks, expected[role])

    def test_input_order_never_matters(self):
        items = buttons(10)
        base = screen.survey(snap(items), 'button')
        rng = random.Random(7)
        for _ in range(5):
            rng.shuffle(items)
            self.assertEqual(screen.survey(snap(items), 'button'), base)

    def test_numbers_are_the_spoken_ordinals(self):
        items = buttons(8)
        items[2]['enabled'] = False
        result, _ = screen.survey(snap(items), 'button')
        for rank, x, y, w, h in result.marks:
            intent = LiveIntent('locate', role='button', ordinal=rank)
            candidate, code = screen.resolve(snap(items), intent)
            self.assertEqual((code, tuple(candidate.frame)), ('located', (x, y, w, h)))

    def test_disabled_and_unlabeled_leave_gaps(self):
        items = buttons(6)
        items[1]['enabled'] = False
        items[3]['label'] = ' '
        result, reason = screen.survey(snap(items), 'button')
        self.assertEqual(reason, 'survey_marked')
        self.assertEqual(dict(result.counts)['button'], 6)
        self.assertEqual([m[0] for m in result.marks], [1, 3, 5, 6])

    def test_nothing_markable(self):
        items = buttons(2)
        for it in items:
            it['enabled'] = False
        self.assertEqual(screen.survey(snap(items), 'button'), (None, 'survey_none'))
        self.assertEqual(screen.survey(snap(every_kind()[:2]), 'link'), (None, 'survey_none'))
        counted, _ = screen.survey(snap(items))
        self.assertEqual((dict(counted.counts)['button'], counted.ordered), (2, ()))

    def test_empty_screen_counts_zero(self):
        result, reason = screen.survey(snap([]))
        self.assertEqual((reason, dict(result.counts), result.ordered), ('survey_counted', dict.fromkeys(ROLES, 0), ()))

    def test_incomplete_refuses(self):
        self.assertEqual(screen.survey(snap(every_kind(), complete=False)), (None, 'incomplete_snapshot'))
        self.assertEqual(screen.survey(snap(every_kind(), complete=False), 'button'), (None, 'incomplete_snapshot'))

    def test_private_fields_are_never_counted_or_numbered(self):
        items = every_kind() + [el(11, 'AXSecureTextField', '', 300, 140, w=200),
                                el(12, 'AXTextField', '비밀번호', 300, 100, w=200)]
        result, _ = screen.survey(snap(items))
        self.assertEqual(dict(result.counts)['text'], 2)
        self.assertNotIn('text', result.ordered)
        self.assertEqual(screen.survey(snap(items), 'text'), (None, 'survey_order_unclear'))
        self.assertEqual(screen.survey(snap(items), 'button')[1], 'survey_marked')

    def test_partly_outside_is_not_ordered(self):
        items = buttons(3) + [el(9, 'AXButton', 'edge', 780, 300)]
        result, _ = screen.survey(snap(items))
        self.assertEqual(dict(result.counts)['button'], 3)
        self.assertNotIn('button', result.ordered)
        self.assertEqual(screen.survey(snap(items), 'button'), (None, 'survey_order_unclear'))

    def test_stacked_controls_are_not_ordered(self):
        items = [el(1, 'AXButton', 'a', 20, 20), el(2, 'AXButton', 'b', 40, 25)]
        self.assertEqual(screen.survey(snap(items), 'button'), (None, 'survey_order_unclear'))

    def test_twelve_marks_at_most(self):
        result, _ = screen.survey(snap(buttons(30)), 'button')
        self.assertEqual(dict(result.counts)['button'], 30)
        self.assertEqual([m[0] for m in result.marks], list(range(1, 13)))

    def test_too_many_is_capped_and_not_ordered(self):
        items = [el(i, 'AXLink', f'l{i}', 5 + (i % 10) * 70, 5 + (i // 10) * 2, w=60, h=4) for i in range(201)]
        result, _ = screen.survey(snap(items, window=[0, 0, 800, 600]))
        self.assertEqual(dict(result.counts)['link'], 200)
        self.assertNotIn('link', result.ordered)

    def test_non_integer_places_refuse(self):
        items = buttons(2)
        items[0]['frame'] = [20.5, 20, 60, 22]
        self.assertEqual(screen.survey(snap(items), 'button'), (None, 'survey_order_unclear'))
        self.assertEqual(screen.survey(snap(buttons(2), window=[0.0, 0, 800, 600])), (None, 'malformed_snapshot'))
        self.assertEqual(screen.survey(snap(buttons(2), window=[0, 0, 800, True])), (None, 'malformed_snapshot'))

    def test_malformed_and_unknown(self):
        self.assertEqual(screen.survey({'epoch': EPOCH}), (None, 'malformed_snapshot'))
        self.assertEqual(screen.survey(snap([]), 'menu'), (None, 'unsupported_intent'))
        self.assertEqual(screen.survey(snap([]), None), (None, 'unsupported_intent'))
        bad = snap(buttons(1))
        bad['items'][0]['secret'] = 'x'
        self.assertEqual(screen.survey(bad), (None, 'malformed_snapshot'))

    def test_a_survey_is_never_a_target(self):
        self.assertEqual(screen.resolve(snap(every_kind()), LiveIntent('survey', role='button')),
                         (None, 'unsupported_intent'))


# ---------------------------------------------------------------- every shown number can be asked for
TEN_TO_TWELVE = {
    10: ('열 번째 버튼 찾아줘', '열째 버튼 어디야', '10번째 버튼 찾아줘', 'find the tenth button', 'show me the 10th button'),
    11: ('열한 번째 버튼 찾아줘', '열한째 버튼 어디야', '11번째 버튼 찾아줘', 'find the eleventh button',
         'where is the 11th button'),
    12: ('열두 번째 버튼 찾아줘', '열두째 버튼 어디야', '열둘째 버튼 보여 줘', '12번째 버튼 찾아줘', 'find the twelfth button',
         'highlight the 12th button'),
}


class OrdinalTests(unittest.TestCase):
    """A badge shown is the ordinal a later, separate "n번째 ○○" resolves to on a fresh read."""

    def test_every_badge_number_is_a_spoken_ordinal(self):
        words = ('첫', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉', '열', '열한', '열두')
        for n, word in enumerate(words, 1):
            for role, noun, en in (('button', '버튼', 'button'), ('link', '링크', 'link'), ('checkbox', '체크박스', 'checkbox')):
                with self.subTest(n=n, role=role):
                    for text in (f'{word} 번째 {noun} 찾아줘', f'{n}번째 {noun} 어디야'):
                        intent = classify(text, final=True)
                        self.assertEqual((intent.kind, intent.role, intent.ordinal, intent.position, intent.role_label),
                                         ('locate', role, n, '', ''), text)
                        self.assertFalse(intent.effectful)
        for n, texts in TEN_TO_TWELVE.items():
            for text in texts:
                with self.subTest(text=text):
                    intent = classify(text, final=True)
                    self.assertEqual((intent.kind, intent.role, intent.ordinal, intent.query, intent.role_label),
                                     ('locate', 'button', n, '', ''))
                    partial = classify(text, final=False)
                    self.assertEqual((partial.kind, partial.reason, partial.ordinal), ('hold', 'partial', n))

    def test_badges_ten_to_twelve_resolve_to_their_places(self):
        items = buttons(15)
        result, _ = screen.survey(snap(items), 'button')
        self.assertEqual([m[0] for m in result.marks], list(range(1, 13)))
        for n, texts in TEN_TO_TWELVE.items():
            mark = result.marks[n - 1]
            for text in texts:
                with self.subTest(text=text):
                    candidate, code = screen.resolve(snap(items), classify(text))
                    self.assertEqual((code, tuple(candidate.frame)), ('located', mark[1:]))
        self.assertEqual(screen.resolve(snap(buttons(11)), classify('열두 번째 버튼 찾아줘')), (None, 'not_found'))

    def test_effects_and_rows_keep_their_r2_words(self):
        for text in ('열한 번째 버튼 눌러줘', '열두 번째 버튼 제출해줘', 'click the eleventh button', 'press the 12th button',
                     '열한 번째 줄 금액 5000원으로 바꿔 줘', '열두 번째 줄 제출해 줘', '열두째 줄 금액 오천 원으로 바꿔줘',
                     '열한 번째 저장 버튼 찾아줘', '열한 번째 버튼 찾지 마', '열세 번째 버튼 찾아줘'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    intent = classify(text, final=final)
                    self.assertNotIn(intent.kind, ('set_amount', 'submit', 'flow', 'scroll', 'survey'))
                    self.assertIsNone(intent.row)
                    self.assertIsNone(intent.amount)
                    if intent.kind == 'locate':
                        self.assertNotIn(intent.ordinal, (11, 12))
        # The R2 row words still stop at ten; digits name any row as before.
        self.assertEqual(classify('열 번째 줄 금액 어디야').row, 10)
        self.assertIsNone(classify('열한 번째 줄 금액 어디야').row)
        self.assertEqual(classify('12번째 줄 제출해 줘').row, 12)


# ---------------------------------------------------------------- closed frame
COUNTS = {'button': 3, 'link': 1, 'search': 0, 'text': 0, 'checkbox': 0, 'radio': 0, 'popup': 2}
COUNTED = dict(kind='survey', counts=COUNTS, ordered=['button', 'link', 'popup'], window_frame=[0, 0, 800, 600])
MARKED = dict(COUNTED, mark_kind='button', marks=[[1, 20, 20, 60, 22], [3, 200, 20, 60, 22]])


class WireTests(unittest.TestCase):
    def test_counted_frame_is_exact(self):
        reply = lr.make_reply(EPOCH, 'surveyed', 'survey_counted', label='저장', amount=1, row=2, token='c' * 32,
                              reference=binding(1), target_frame=[1, 1, 9, 9], **COUNTED)
        self.assertEqual(list(reply), ['epoch', 'state', 'kind', 'reason', 'counts', 'ordered', 'window_frame'])
        self.assertEqual((reply['counts'], reply['ordered']), (COUNTS, ['button', 'link', 'popup']))

    def test_marked_frame_is_exact(self):
        reply = lr.make_reply(EPOCH, 'surveyed', 'survey_marked', **MARKED)
        self.assertEqual(list(reply), ['epoch', 'state', 'kind', 'reason', 'counts', 'ordered', 'window_frame',
                                       'mark_kind', 'marks'])
        self.assertEqual(reply['marks'], MARKED['marks'])

    def test_runtime_result_round_trips(self):
        result, reason = screen.survey(snap(every_kind()), 'radio')
        reply = lr.make_reply(EPOCH, 'surveyed', reason, kind='survey', counts=dict(result.counts),
                              ordered=list(result.ordered), window_frame=list(result.window_frame),
                              mark_kind=result.mark_kind, marks=[list(m) for m in result.marks])
        self.assertEqual(reply['marks'], [[1, 20, 220, 60, 22], [2, 100, 220, 60, 22]])
        json.dumps(reply)

    def test_forged_bodies_are_errors(self):
        error = {'epoch': EPOCH, 'state': 'error', 'reason': 'internal_error', 'kind': 'survey'}
        forged = [
            ('survey_counted', dict(COUNTED, counts={**COUNTS, 'button': True})),
            ('survey_counted', dict(COUNTED, counts={**COUNTS, 'button': 3.0})),
            ('survey_counted', dict(COUNTED, counts={**COUNTS, 'button': '3'})),
            ('survey_counted', dict(COUNTED, counts={**COUNTS, 'button': 201})),
            ('survey_counted', dict(COUNTED, counts={**COUNTS, 'button': -1})),
            ('survey_counted', dict(COUNTED, counts={k: v for k, v in COUNTS.items() if k != 'popup'})),
            ('survey_counted', dict(COUNTED, counts={**COUNTS, 'menu': 1})),
            ('survey_counted', dict(COUNTED, ordered=['link', 'button'])),
            ('survey_counted', dict(COUNTED, ordered=['button', 'button'])),
            ('survey_counted', dict(COUNTED, ordered=['button', 'search'])),
            ('survey_counted', dict(COUNTED, ordered=['menu'])),
            ('survey_counted', dict(COUNTED, ordered='button')),
            ('survey_counted', dict(COUNTED, window_frame=[0.0, 0, 800, 600])),
            ('survey_counted', dict(COUNTED, window_frame=[0, 0, 0, 600])),
            ('survey_counted', dict(COUNTED, window_frame=None)),
            ('survey_counted', MARKED),
            ('survey_marked', COUNTED),
            ('surveyed', COUNTED),
            ('survey_marked', dict(MARKED, mark_kind='search')),
            ('survey_marked', dict(MARKED, mark_kind='radio')),
            ('survey_marked', dict(MARKED, marks=[])),
            ('survey_marked', dict(MARKED, marks=[[n, 20 + n * 62, 20, 60, 22] for n in range(1, 4)] + [[4, 0, 0, 9, 9]])),
            ('survey_marked', dict(MARKED, marks=[[2, 20, 20, 60, 22], [1, 200, 20, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[1, 20, 20, 60, 22], [1, 200, 20, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[0, 20, 20, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[True, 20, 20, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[1, 20.0, 20, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[1, 20, 20, 3, 22]])),
            ('survey_marked', dict(MARKED, marks=[[1, 770, 20, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[1, -1, 20, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[1, 20, 20, 60, 22], [2, 50, 30, 60, 22]])),
            ('survey_marked', dict(MARKED, marks=[[1, 20, 20, 60]])),
            ('survey_marked', dict(MARKED, marks=[[1, 20, 20, 60, 22, 0]])),
            ('survey_marked', dict(MARKED, marks='1')),
        ]
        for reason, fields in forged:
            with self.subTest(reason=reason, fields=fields):
                self.assertEqual(lr.make_reply(EPOCH, 'surveyed', reason, **fields), error)

    def test_more_than_twelve_rows_refused(self):
        counts = {**COUNTS, 'button': 20}
        marks = [[n, 5 + (n - 1) * 60, 20, 50, 22] for n in range(1, 14)]
        fields = dict(MARKED, counts=counts, marks=marks, window_frame=[0, 0, 1000, 600])
        self.assertEqual(lr.make_reply(EPOCH, 'surveyed', 'survey_marked', **fields)['state'], 'error')
        fields['marks'] = marks[:12]
        self.assertEqual(lr.make_reply(EPOCH, 'surveyed', 'survey_marked', **fields)['state'], 'surveyed')

    def test_refusals_carry_only_four_keys(self):
        for state, reason in [('held', 'snapshot_incomplete'), ('held', 'survey_none'),
                              ('held', 'survey_order_unclear'), ('stopped', 'user_stop'), ('error', 'snapshot_malformed')]:
            with self.subTest(state=state):
                self.assertEqual(lr.make_reply(EPOCH, state, reason, label='x', amount=1, **MARKED),
                                 {'epoch': EPOCH, 'state': state, 'reason': reason, 'kind': 'survey'})

    def test_other_states_of_survey_kind_are_errors(self):
        for state in ('preview', 'located', 'confirm', 'verified', 'dispatched', 'unknown'):
            with self.subTest(state=state):
                self.assertEqual(lr.make_reply(EPOCH, state, 'x', token='c' * 32, **MARKED),
                                 {'epoch': EPOCH, 'state': 'error', 'reason': 'internal_error', 'kind': 'survey'})

    def test_surveyed_belongs_to_survey_only(self):
        for kind in ('locate', 'scroll', 'set_amount', None):
            with self.subTest(kind=kind):
                self.assertEqual(lr.make_reply(EPOCH, 'surveyed', 'survey_counted', **dict(COUNTED, kind=kind)),
                                 {'epoch': EPOCH, 'state': 'error', 'reason': 'internal_error'})

    def test_old_kinds_never_carry_survey_fields(self):
        for kind, state in [('locate', 'located'), ('set_amount', 'confirm'), ('submit', 'held'), ('flow', 'confirm')]:
            with self.subTest(kind=kind):
                reply = lr.make_reply(EPOCH, state, 'x', token='c' * 32, **dict(MARKED, kind=kind))
                self.assertFalse({'counts', 'ordered', 'mark_kind', 'marks'} & set(reply))
                self.assertEqual(reply.get('kind'), kind)


# ---------------------------------------------------------------- session
class SurveyDriver:
    def __init__(self, live):
        self.live = live
        self.calls = []

    def observe(self, target, **kwargs):
        self.calls.append(('observe', target, kwargs))
        return {'type': 'observation', 'obs_id': 'o1', 'tree': 'x', 'live': json.loads(json.dumps(self.live))}

    def act(self, *args, **kwargs):
        self.calls.append(('act', args, kwargs))
        raise AssertionError('a survey never acts')

    def scope_window(self, target, window_id):
        self.calls.append(('scope_window', target, window_id))
        return {'type': 'window_scope', 'window_id': window_id}

    def release_targets(self):
        self.calls.append(('release_targets',))
        return {'type': 'targets_released', 'observation_invalidated': True}


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.pipes = Pipes()
        self.addCleanup(self.pipes.close)

    def run_final(self, live, text):
        driver = SurveyDriver(live)
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)

        def select(*args, **kwargs):
            raise AssertionError('a survey never selects a target')
        session = lr.LiveSession(ARGS, driver, channel, classify=classify, select=select)
        done = session._handle(req('final', text))
        self.assertTrue(done)
        self.assertIsNone(session.card)
        self.assertFalse(session.dispatched)
        self.assertEqual([c[0] for c in driver.calls], ['observe'])
        self.assertEqual(driver.calls[0][2], {'unhide': False})        # the ordinary look, no private flag
        replies = self.pipes.replies()
        self.assertEqual(len(replies), 1)
        return replies[0]

    def test_counted(self):
        reply = self.run_final(snap(every_kind()), '이 화면에 뭐가 있어?')
        self.assertEqual(reply, {'epoch': EPOCH, 'state': 'surveyed', 'kind': 'survey', 'reason': 'survey_counted',
                                 'counts': {'button': 2, 'link': 1, 'search': 1, 'text': 2, 'checkbox': 1,
                                            'radio': 2, 'popup': 1},
                                 'ordered': list(ROLES), 'window_frame': WINDOW})

    def test_marked(self):
        reply = self.run_final(snap(every_kind()), 'number the buttons')
        self.assertEqual((reply['reason'], reply['mark_kind'], reply['marks']),
                         ('survey_marked', 'button', [[1, 20, 20, 60, 22], [2, 100, 20, 60, 22]]))
        self.assertNotIn('저장', json.dumps(reply, ensure_ascii=False))

    def test_refusals(self):
        cases = [(snap(every_kind(), complete=False), '버튼에 번호 붙여 줘', 'held', 'snapshot_incomplete'),
                 (snap(every_kind()[:2]), '링크 번호 보여 줘', 'held', 'survey_none'),
                 (snap(buttons(3) + [el(9, 'AXButton', 'edge', 780, 300)]), '버튼에 번호 붙여 줘', 'held',
                  'survey_order_unclear'),
                 (dict(snap([]), window_frame=[0.5, 0, 800, 600]), '화면에 뭐 있어', 'error', 'snapshot_malformed')]
        for live, text, state, reason in cases:
            with self.subTest(reason=reason):
                self.setUp()
                self.assertEqual(self.run_final(live, text),
                                 {'epoch': EPOCH, 'state': state, 'reason': reason, 'kind': 'survey'})

    def test_bad_look_is_an_error(self):
        live = snap(every_kind())
        live['epoch'] = 'b' * 32
        self.assertEqual(self.run_final(live, '화면에 뭐 있어'),
                         {'epoch': EPOCH, 'state': 'error', 'reason': 'target_changed', 'kind': 'survey'})

    def test_the_eleventh_and_twelfth_badges_are_asked_for_on_a_fresh_read(self):
        shown = self.run_final(snap(buttons(15)), '버튼에 번호 붙여 줘')
        self.assertEqual([m[0] for m in shown['marks']], list(range(1, 13)))
        moved = [dict(b, frame=[b['frame'][0], b['frame'][1] + 200, 60, 22]) for b in buttons(15)]
        for text, n in (('열한 번째 버튼 찾아줘', 11), ('열두 번째 버튼 찾아줘', 12), ('find the eleventh button', 11),
                        ('12th button 어디야', None)):
            with self.subTest(text=text):
                self.setUp()
                driver = SurveyDriver(snap(moved))
                channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
                session = lr.LiveSession(ARGS, driver, channel, classify=classify)
                self.assertTrue(session._handle(req('final', text)))
                reply = self.pipes.replies()[-1]
                self.assertEqual([c[0] for c in driver.calls].count('observe'), 1, 'one fresh read of its own')
                self.assertFalse([c for c in driver.calls if c[0] == 'act'])
                if n is None:
                    self.assertNotEqual(reply['state'], 'located')
                    continue
                old = shown['marks'][n - 1]
                self.assertEqual((reply['state'], reply.get('kind')), ('located', 'locate'), reply)
                # The new screen's place, not the number shown before.
                self.assertEqual(reply['target_frame'], [float(old[1]), float(old[2] + 200), 60.0, 22.0])

    def locate_fresh(self, live, text):
        """A separate directive: its own session, one read, no act; returns its reply."""
        self.setUp()
        driver = SurveyDriver(live)
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        session = lr.LiveSession(ARGS, driver, channel, classify=classify)
        self.assertTrue(session._handle(req('final', text)))
        self.assertEqual([c[0] for c in driver.calls].count('observe'), 1, 'one fresh read of its own')
        self.assertFalse([c for c in driver.calls if c[0] == 'act'])
        self.assertIsNone(session.card)
        self.assertFalse(session.dispatched)
        replies = self.pipes.replies()
        self.assertFalse([r for r in replies if r['state'] in ('confirm', 'dispatched', 'verified')])
        return replies[-1]

    def test_badge_number_with_its_kind_is_located_on_a_fresh_read(self):
        items = [el(1, 'AXButton', '저장', 20, 20), el(2, 'AXButton', '취소', 100, 20), el(3, 'AXButton', '삭제', 180, 20),
                 el(4, 'AXLink', '처음', 20, 60), el(5, 'AXLink', '다음', 100, 60)]
        shown = self.run_final(snap(items), '버튼에 번호 붙여 줘')
        self.assertEqual(shown['marks'][1], [2, 100, 20, 60, 22])
        for text in ('2번 버튼 찾아줘', '버튼 2번 어디야?', 'where is button number 2?', 'find button number 2'):
            with self.subTest(text=text, screen='same'):
                found = self.locate_fresh(snap(items), text)
                self.assertEqual((found['state'], found.get('kind'), found['target_frame']),
                                 ('located', 'locate', [100.0, 20.0, 60.0, 22.0]))
        # Sorted differently since the badges: "2번" is the second button now, never the old place.
        resorted = [dict(items[2], frame=[20, 20, 60, 22]), dict(items[0], frame=[100, 20, 60, 22]),
                    dict(items[1], frame=[180, 20, 60, 22])] + items[3:]
        for text in ('2번 버튼 찾아줘', 'where is button number 2?'):
            with self.subTest(text=text, screen='resorted'):
                found = self.locate_fresh(snap(list(reversed(resorted))), text)
                self.assertEqual((found['state'], found.get('label'), found['target_frame']),
                                 ('located', '저장', [100.0, 20.0, 60.0, 22.0]))
        found = self.locate_fresh(snap(items), 'show me link number 2')
        self.assertEqual((found.get('label'), found['target_frame']), ('다음', [100.0, 60.0, 60.0, 22.0]))
        gone = self.locate_fresh(snap(items[:1] + items[3:]), '2번 버튼 찾아줘')
        self.assertEqual((gone['state'], gone.get('label')), ('held', None))

    def test_badge_number_never_releases_a_private_field(self):
        items = [el(1, 'AXTextField', '아이디', 20, 20, w=200), el(2, 'AXTextField', '인증번호', 20, 60, w=200),
                 el(3, 'AXButton', '확인', 20, 100)]
        counted = self.run_final(snap(items), '이 화면에 뭐가 있어?')
        self.assertNotIn('text', counted['ordered'])
        for text in ('2번 입력란 어디야', '입력창 2번 찾아줘', 'find text field number 2'):
            with self.subTest(text=text):
                held = self.locate_fresh(snap(items), text)
                self.assertEqual((held['state'], held['reason']), ('held', 'target_not_found'))
                self.assertNotIn('label', held)
                self.assertNotIn('target_frame', held)

    def test_number_without_kind_never_looks(self):
        driver = SurveyDriver(snap(every_kind()))
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        session = lr.LiveSession(ARGS, driver, channel, classify=classify, select=lambda *a, **k: None)
        self.assertTrue(session._handle(req('final', '2번 어디야')))
        self.assertEqual(driver.calls, [])
        self.assertEqual(self.pipes.replies(), [{'epoch': EPOCH, 'state': 'held', 'reason': 'number_without_role'}])

    def test_partial_never_surveys(self):
        driver = SurveyDriver(snap(every_kind()))
        channel = lr.LiveChannel(self.pipes.in_r, self.pipes.out_w, EPOCH)
        session = lr.LiveSession(ARGS, driver, channel, classify=classify, select=lambda *a, **k: None)
        session._handle(req('partial', '이 화면에 뭐가 있어'))
        os.close(self.pipes.out_w)
        self.pipes.out_w = None
        data = os.read(self.pipes.out_r, 65536).decode()
        self.assertNotIn('survey', data)
        self.assertFalse(any(c[0] == 'act' for c in driver.calls))


if __name__ == '__main__':
    unittest.main()
