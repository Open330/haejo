"""Strict Haejo Live vertical-scroll grammar (R3 approved contract), classifier only.

Pure: no runtime, helper, screen or microphone. A scroll intent comes only from one
exact final sentence and carries nothing but its direction code; every other sentence
about scrolling holds, and no other kind ever gains a ``scroll`` field.
"""
import unicodedata
import unittest

from haejo.live_intent import EFFECTFUL_KINDS, SCROLL_CODES, LiveIntent, classify

EXACT = {
    '맨 위로 스크롤해 줘': 'top', '맨 위로 스크롤해 주세요': 'top', '맨 위로 가 줘': 'top', '맨 위로 가 주세요': 'top',
    '맨 아래로 스크롤해 줘': 'bottom', '맨 아래로 스크롤해 주세요': 'bottom', '맨 아래로 가 줘': 'bottom',
    '맨 아래로 가 주세요': 'bottom',
    '위로 조금 스크롤해 줘': 'up', '조금 위로 스크롤해 줘': 'up', '위로 조금 스크롤해 주세요': 'up',
    '조금 위로 스크롤해 주세요': 'up',
    '아래로 조금 스크롤해 줘': 'down', '조금 아래로 스크롤해 줘': 'down', '아래로 조금 스크롤해 주세요': 'down',
    '조금 아래로 스크롤해 주세요': 'down',
    'scroll to the top': 'top', 'scroll to the bottom': 'bottom', 'scroll up a little': 'up',
    'scroll down a little': 'down',
}


def fields(r):
    return (r.query, r.row, r.amount, r.corrected, r.reason, r.flow_name, r.relative, r.submit_forbidden,
            r.deictic, r.spoken, r.role, r.ordinal, r.position, r.role_label)


BLANK = ('', None, None, False, '', '', False, False, False, '', '', None, '', '')


class ExactSentenceTests(unittest.TestCase):
    def test_each_exact_sentence_is_one_scroll_and_nothing_else(self):
        for text, code in EXACT.items():
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.scroll), ('scroll', code))
                self.assertTrue(r.effectful)
                self.assertEqual(fields(r), BLANK)

    def test_spacing_width_case_nfd_and_a_final_period(self):
        for text, code in (('맨위로스크롤해줘', 'top'), ('맨  아래로   가  줘', 'bottom'), ('  조금 위로 스크롤 해 줘 ', 'up'),
                           (unicodedata.normalize('NFD', '아래로 조금 스크롤해 줘'), 'down'),
                           ('맨 위로 스크롤해 줘.', 'top'), ('Scroll To The Bottom', 'bottom'),
                           ('ｓｃｒｏｌｌ ｕｐ ａ ｌｉｔｔｌｅ', 'up'), ('scroll down a little.', 'down')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.scroll), ('scroll', code))

    def test_partial_never_scrolls(self):
        for text in EXACT:
            with self.subTest(text=text):
                p = classify(text, final=False)
                self.assertEqual((p.kind, p.reason, p.scroll), ('hold', 'partial', ''))
                self.assertFalse(p.effectful)
                self.assertIsNone(p.row)
        self.assertEqual(classify('맨 위로 스크롤해 줘 그만', final=False).kind, 'hold')
        self.assertEqual(classify('그만', final=False).kind, 'stop')


class HeldSentenceTests(unittest.TestCase):
    def held(self, text, reason=None):
        for final in (True, False):
            r = classify(text, final=final)
            self.assertNotIn(r.kind, EFFECTFUL_KINDS, msg=text)
            self.assertEqual(r.scroll, '', msg=text)
            if final and reason is not None:
                self.assertEqual((r.kind, r.reason), ('hold', reason), msg=text)

    def test_amount_missing_or_other_than_a_little(self):
        for text in ('위로 스크롤해 줘', '아래로 스크롤해 줘', '아래로 많이 스크롤해 줘', '아래로 3번 스크롤해 줘',
                     '아래로 10퍼센트 스크롤해 줘', '맨 아래로 스크롤', '아래로 좀 스크롤해 줘', '조금 더 아래로 스크롤해 줘',
                     'scroll down', 'scroll up a lot', 'scroll down 3 times'):
            with self.subTest(text=text):
                self.held(text, 'scroll_unit_required')

    def test_bare_and_loose_sentences_hold(self):
        for text in ('맨 위로', '맨 아래로', '위로 조금', '조금 아래로', '스크롤해 줘', '스크롤', '아래로 조금 가 줘', '위로 가 줘',
                     '맨 밑으로 가 줘', '맨 위로 스크롤해줘요', '맨 위로 스크롤 해', '한 페이지 아래로 스크롤해 줘',
                     '페이지 맨 아래로 스크롤해 줘', 'scroll', 'scroll to top', 'please scroll to the top',
                     'scroll to the top please', 'go to the top', 'scroll down a little bit'):
            with self.subTest(text=text):
                self.held(text)

    def test_question_quote_symbol_and_emoji(self):
        for text, reason in (('맨 위로 스크롤해 줘?', 'question'), ('맨 위로 가 줘？', 'question'),
                             ('scroll to the top?', 'question'), ('"맨 위로 스크롤해 줘"', 'quoted'),
                             ('‘아래로 조금 스크롤해 줘’', 'quoted'), ('맨 위로 스크롤해 줘!', 'unsupported'),
                             ('맨 위로 스크롤해 줘~', 'unsupported'), ('맨 위로, 스크롤해 줘', 'unsupported'),
                             ('맨 위로 스크롤해 줘…', 'unsupported'), ('맨 위로 스크롤해 줘 😀', None),
                             ('😀 아래로 조금 스크롤해 줘', None), ('맨 위로 스크롤해 줘 ♪', None)):
            with self.subTest(text=text):
                self.held(text, reason)

    def test_malformed_text_holds(self):
        for text in ('맨 위로 스크롤해 줘​', '맨 위로 스크롤해 줘�', '맨 위로 스크롤ㅎㅐ 줘', '맨 위로 스크롤해 줘\x00',
                     '맨 위로 스크롤해 줘́', '맨 위로 스크롤해 줘\ud800', '가' * 201):
            with self.subTest(text=repr(text)[:30]):
                self.held(text)
        self.assertEqual(classify(None).kind, 'hold')
        self.assertEqual(classify(b'scroll to the top').kind, 'hold')

    def test_negated_corrected_and_mixed(self):
        for text, reason in (('스크롤하지 마', 'negated'), ('맨 위로 스크롤하지 마', 'negated'),
                             ('아래로 조금 스크롤하지 마세요', 'negated'), ("don't scroll down a little", 'negated'),
                             ('do not scroll to the top', 'negated'), ('맨 위로 스크롤해 줘 제출하지 마', 'negated'),
                             ('아니 맨 위로 스크롤해 줘', 'unsupported_correction'),
                             ('아래로 조금 아니 위로 조금 스크롤해 줘', 'unsupported_correction'),
                             ('맨 위로 스크롤해 줘 아니 맨 아래로 스크롤해 줘', 'unsupported_correction'),
                             ('맨 위로 스크롤해 줘 그리고 저장 눌러줘', None), ('맨 위로 스크롤해 줘 5만 원', None),
                             ('두 번째 줄 맨 위로 스크롤해 줘', None), ('맨 위로 스크롤해 줘 제출해 줘', None),
                             ('맨 위로 스크롤해 줘 그만', None), ('식비 플로우 실행해 줘 맨 위로 스크롤해 줘', None),
                             ('맨 위로 스크롤해 줘 두 번째 링크 어디야', None)):
            with self.subTest(text=text):
                self.held(text, reason)

    def test_flow_names_never_open_a_scroll(self):
        r = classify('맨 위로 스크롤해 줘', flows=('맨 위로 스크롤',))
        self.assertEqual((r.kind, r.scroll, r.flow_name), ('scroll', 'top', ''))
        r = classify('맨 위로 스크롤 플로우 실행해 줘', flows=('맨 위로 스크롤',))
        self.assertEqual((r.kind, r.scroll), ('flow', ''))


class OtherKindsUnchangedTests(unittest.TestCase):
    def test_r2_and_locate_sentences_keep_their_kind(self):
        for text, kind in (('맨 위 거 어디야', 'locate'), ('맨 위 링크 찾아줘', 'locate'), ('스크롤 버튼 어디야', 'locate'),
                           ('위로 스크롤 버튼 어디야', 'locate'), ('위에 거', 'locate'), ('아래 거', 'locate'),
                           ('두 번째 줄 5만 원으로 바꿔 줘', 'set_amount'), ('제출해 줘', 'submit'), ('그만', 'stop'),
                           ('되돌려 줘', 'undo')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.scroll), (kind, ''))

    def test_scroll_field_is_bound_to_the_scroll_kind(self):
        self.assertEqual(SCROLL_CODES, frozenset({'top', 'bottom', 'up', 'down'}))
        self.assertEqual(LiveIntent('scroll', scroll='up').scroll, 'up')
        for bad in (dict(kind='scroll'), dict(kind='scroll', scroll='left'), dict(kind='scroll', scroll='TOP'),
                    dict(kind='scroll', scroll=1), dict(kind='locate', scroll='top'), dict(kind='hold', scroll='down'),
                    dict(kind='set_amount', row=1, amount=5000, scroll='top'),
                    dict(kind='scroll', scroll='top', row=1), dict(kind='scroll', scroll='top', amount=1000),
                    dict(kind='scroll', scroll='top', query='x'), dict(kind='scroll', scroll='top', corrected=True),
                    dict(kind='scroll', scroll='top', reason='question'), dict(kind='scroll', scroll='top', flow_name='f'),
                    dict(kind='scroll', scroll='top', relative=True), dict(kind='scroll', scroll='top', deictic=True),
                    dict(kind='scroll', scroll='top', submit_forbidden=True), dict(kind='scroll', scroll='top', spoken='x'),
                    dict(kind='scroll', scroll='top', role='link'), dict(kind='scroll', scroll='down', role='link', ordinal=1)):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    LiveIntent(**bad)
        self.assertIn("scroll='top'", repr(classify('맨 위로 스크롤해 줘')))


if __name__ == '__main__':
    unittest.main()
