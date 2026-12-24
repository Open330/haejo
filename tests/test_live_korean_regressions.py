"""Korean red-team regressions for haejo.live_intent.classify.

Supplements tests/test_live_intent.py.  ``SafetyRegressionTests`` pin
behaviour that was already safe when first reviewed.  ``FixedRegressionTests``
pin fixed regressions: each is a minimal, realistic utterance that once
yielded an effectful intent with a wrong amount/row.  They only assert "not
that effect", never a particular grammar for the fix.
"""

import itertools
import unittest

from haejo.live_intent import EFFECTFUL_KINDS, classify


def summary(intent):
    return (intent.kind, intent.row, intent.amount, intent.corrected)


class SafetyRegressionTests(unittest.TestCase):
    def assertNotEffectful(self, text, **kwargs):
        r = classify(text, **kwargs)
        self.assertNotIn(r.kind, EFFECTFUL_KINDS, msg=f'{text!r} -> {summary(r)}')
        return r

    def test_negative_forms_never_act(self):
        stems = ('제출하', '5만 원으로 바꾸', '5만 원 넣', '되돌리', '두 번째 줄 제출하', '월말 정산 플로우 실행하')
        endings = ('지 마', '지 마요', '지 마세요', '지 마라', '지 말아 줘', '지 말아요', '지 말자', '지 않아도 돼',
                   '면 안 돼', '지 말고', '지는 마')
        for stem, ending in itertools.product(stems, endings):
            for prefix in ('', '아니 ', '두 번째 줄 3만 원 아니 '):
                with self.subTest(stem=stem, ending=ending, prefix=prefix):
                    self.assertNotEffectful(prefix + stem + ending, flows=['월말 정산'])

    def test_cancel_words_never_act(self):
        for text in ('제출 취소', '제출 취소해 줘', '5만 원으로 바꿔 줘 취소', '제출해 줘, 아니 취소',
                     '실행 취소 말고 5만 원', '월말 정산 플로우 실행 취소', '방금 거 취소해 줘', '취소 취소'):
            with self.subTest(text=text):
                self.assertNotEffectful(text, flows=['월말 정산'])

    def test_conditional_or_hedged_corrections_hold(self):
        for text in ('3만 원 아니면 5만 원', '3만 원 아닌데 5만 원', '3만 원 맞아? 아니 5만 원', '3만 원 아니 5',
                     '두 번째 줄 3 아니 5만 원', '두 번째 줄 금액을 3만 원으로, 아니 아니', '3만 원으로 바꿔 줘 아니 잠깐',
                     '제출 안 하고 5만 원으로 바꿔 줘', '두 번째 줄은 제출 말고', '5만 원 말고 다른 거'):
            with self.subTest(text=text):
                self.assertNotEffectful(text)

    def test_last_correction_wins_without_merging(self):
        for text, expected in (('두 번째 줄 3만 원 아니 3만', ('set_amount', 2, 30000, True)),
                               ('두 번째 줄 5만 원 아니 두 번째 줄 5만 원', ('set_amount', 2, 50000, True)),
                               ('3만 원으로, 아니 아니 5만 원으로 바꿔 줘', ('set_amount', None, 50000, True))):
            with self.subTest(text=text):
                self.assertEqual(summary(classify(text)), expected)
        for text in ('금액을 5만 5만 원으로 바꿔 줘', '금액을 5만원 5만원으로 바꿔 줘', '금액을 오천 삼천 원으로 바꿔 줘',
                     '금액을 삼 오만 원으로 바꿔 줘', '금액을 이 삼만 원으로 바꿔 줘', '금액을 일이만 원으로 바꿔 줘',
                     '5만원 입력해 줘 5만원 입력해 줘', '금액을 2만 3 원'):
            with self.subTest(text=text):
                self.assertNotEffectful(text)

    def test_decimal_percent_and_grouping_variants_hold(self):
        for text in ('금액을 30000.00원으로 바꿔 줘', '금액을 ３．５만 원으로 바꿔 줘', '금액을 3,0000원으로 바꿔 줘',
                     '금액을 30.000원으로 바꿔 줘', '금액을 5만 원의 10%로 바꿔 줘', '금액을 50％로 바꿔 줘',
                     '금액을 오십 프로로 바꿔 줘', '금액을 삼 점 오만 원으로 바꿔 줘', '금액을 3/5만 원으로 바꿔 줘',
                     '두 번째 줄 3, 3만 원', '두 번째 줄 3… 3만 원'):
            with self.subTest(text=text):
                self.assertNotEffectful(text)

    def test_double_or_chained_submit_holds(self):
        for text in ('제출해 줘 제출해 줘', '제출해 줘. 제출해 줘', '제출, 제출해 줘', '제출해 줘 아니 제출해 줘',
                     '두 번째 줄 제출 세 번째 줄 제출', '두 번째 줄 제출 아니 세 번째 줄 제출', '네 제출해 줘',
                     '두 번째 줄은 제출, 세 번째 줄은 하지 마', '세 번째 줄은 제출하지 말고 두 번째 줄 제출해 줘'):
            with self.subTest(text=text):
                self.assertNotEffectful(text)

    def test_question_punctuation_variants_hold(self):
        for base in ('제출해 줘', '금액을 5만 원으로 바꿔 줘', '되돌려 줘', '두 번째 줄 제출'):
            for mark in ('?', '？', '﹖', '⁇', '⁈', '?!', '؟', '‽'):
                with self.subTest(base=base, mark=mark):
                    self.assertNotEffectful(base + mark)

    def test_misrecognition_and_malformed_text_hold(self):
        for text in ('런치', '런치 금액을 2만 원으로 바꿔 줘', '제주 해 줘', '새 번째 줄 3만 원', '내 번째 줄 제출',
                     '제출해� 줘', '제출ㅤ해 줘', '제출해̈ 줘', '삼ᄆ만 원 입력해 줘'):
            with self.subTest(text=text):
                self.assertNotEffectful(text)

    def test_flow_allowlist_is_exact(self):
        flows = ['월말 정산', 'Report', 'report']
        self.assertEqual(classify('월말정산 플로우 실행해 줘', flows=flows).flow_name, '월말 정산')
        for text in ('월말 정산 플로우 실행해 줘 아니', '아니 월말 정산 플로우 실행해 줘', 'report 플로우 실행해 줘',
                     '월말 정산 플로우 실행해 줘 월말 정산 플로우 실행해 줘', '월말 정산 플로우를 실행할까'):
            with self.subTest(text=text):
                self.assertNotEffectful(text, flows=flows)

    def test_submit_forbidden_propagates(self):
        for text, kind in (('제출하지 마. 두 번째 줄 3만 원 아니 5만 원', 'set_amount'),
                           ('제출하지 마 그만', 'stop'), ('5만 원 아니 제출하지 마', 'hold'),
                           ('제출은 아직 하지 마 두 번째 줄', 'locate')):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertTrue(r.submit_forbidden)
                    self.assertEqual(r.kind, kind if final or kind in ('stop', 'hold') else 'hold')

    def test_every_partial_prefix_is_inert(self):
        examples = ('두 번째 줄 제출해 줘', '월말 정산 플로우 실행해 줘', '실행 취소해 줘',
                    '세 번째 줄 3만 원 아니 오만 원으로 바꿔 줘', '제출하지 말고 금액을 5만 원으로 바꿔 줘')
        for text in examples:
            for end in range(len(text) + 1):
                with self.subTest(text=text, end=end):
                    self.assertNotEffectful(text[:end], final=False, flows=['월말 정산'])


class FixedRegressionTests(unittest.TestCase):
    """Historical regressions: classify() once produced these unsafe effects."""

    def test_separated_digit_runs_are_not_joined_into_one_amount(self):
        # '금액을 1~2만 원으로 바꿔 줘' once -> set_amount 120000; a range must hold.
        # '금액을 3 3만 원으로 바꿔 줘' (stutter) once -> 330000; '30000 50000원' -> 3000050000.
        cases = [f'금액을 {a}{sep}{b}만 원으로 바꿔 줘' for a, b in ((1, 2), (3, 5)) for sep in ('~', '～', ' ', ':', '·', '。')]
        cases += ['금액을 3 3만 원으로 바꿔 줘', '금액을 30000 50000원으로 바꿔 줘', '두 번째 줄 3 3만 원']
        for text in cases:
            with self.subTest(text=text):
                r = classify(text)
                self.assertNotEqual(r.kind, 'set_amount', msg=f'{text!r} -> {summary(r)}')

    def test_separated_digit_runs_are_not_joined_into_one_row(self):
        # '1 2번 줄 제출해 줘' / '1~2번 줄 제출해 줘' once -> submit row 12.
        for text in ('1 2번 줄 제출해 줘', '1~2번 줄 제출해 줘', '1~2번 줄 3만 원'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertNotIn(r.kind, EFFECTFUL_KINDS, msg=f'{text!r} -> {summary(r)}')

    def test_interjection_is_not_joined_into_numeral(self):
        # '오, 만 원으로 바꿔 줘' ("oh, 10,000 won") once -> set_amount 50000.
        r = classify('오, 만 원으로 바꿔 줘')
        self.assertIn(r.amount, (None, 10000), msg=summary(r))

    def test_enough_idiom_is_not_an_amount(self):
        # '이만 해' / '이만 해 줘' ("that's enough") once -> set_amount 20000.
        for text in ('이만 해', '이만 해 줘'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertNotEqual(r.kind, 'set_amount', msg=f'{text!r} -> {summary(r)}')

    def test_malformed_hangul_does_not_submit(self):
        # Compatibility jamo 'ㅎㅐ ㅈㅝ' are NFKC-composed into '해 줘' -> once submit.
        # A lone surrogate inside the word becomes a space and is compacted -> once submit.
        for text in ('제출ㅎㅐ ㅈㅝ', '제출\ud800해 줘'):
            with self.subTest(text=ascii(text)):
                self.assertNotEqual(classify(text).kind, 'submit')


if __name__ == '__main__':
    unittest.main()
