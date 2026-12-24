import dataclasses
import random
import unicodedata
import unittest

from haejo.live_intent import EFFECTFUL_KINDS, KINDS, LiveIntent, classify, parse_won


def fields(intent):
    return (intent.kind, intent.row, intent.amount, intent.corrected)


class SpecExampleTests(unittest.TestCase):
    def test_label_question_locates(self):
        r = classify('굵게 하는 버튼이 어디야?')
        self.assertEqual((r.kind, r.query, r.relative, r.deictic), ('locate', '굵게', False, False))
        self.assertEqual(classify('저장 버튼 찾아 줘').query, '저장')
        self.assertEqual(classify('제출 버튼 위치만 보여 줘').query, '제출')
        self.assertEqual(classify('제출 버튼 위치만 보여 줘').kind, 'locate')
        self.assertEqual(classify('버튼 어디야').query, '버튼')
        self.assertEqual(classify('글자 색 메뉴 어디야').query, '글자 색 메뉴')

    def test_pointer_questions_locate_read_only(self):
        for text, query in (('여기 어디야?', '여기'), ('여기가 어디야', '여기'), ('이거 어디야?', '이거'),
                            ('이게 어디 있어?', '이거'), ('그거 어디 있어?', '그거')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.query, r.deictic, r.row, r.amount), ('locate', query, True, None, None))
                self.assertIn(repr(query), repr(r))
        for text in ('그거', '여기', '지금 어디야', '나 어디야'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'hold')

    def test_relative_corrections_locate_only(self):
        for text, code in (('그거 아니고 옆에 거', 'adjacent'), ('그거 말고 오른쪽 거', 'right'),
                           ('아니, 그 옆에 있는 거', 'adjacent'),
                           ('그거 말고 왼쪽 거', 'left'), ('아니 다음 거', 'next')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.query, r.relative, r.corrected), ('locate', code, True, True))

    def test_label_correction_is_not_accepted(self):
        self.assertEqual(classify('그거 말고 저장 버튼 어디야').kind, 'hold')

    def test_bare_amount_correction(self):
        for text in ('아니야, 5만 원', '아니, 5만 원', '아니 오만 원', '아니야 5만 원이야'):
            with self.subTest(text=text):
                self.assertEqual(fields(classify(text)), ('set_amount', None, 50000, True))

    def test_lone_no_holds_and_is_never_undo(self):
        for text in ('아니', '아니야', '아니요', '아뇨', '아니, ', '그거 말고', '5만 원 말고'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'hold')

    def test_korean_amount_change(self):
        self.assertEqual(fields(classify('금액을 십오만 삼천 원으로 바꿔 줘')), ('set_amount', None, 153000, False))

    def test_row_amount_correction_never_submits(self):
        for text in ('두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마',
                     '두 번째 줄 3만 원… 아니, 5만 원. 제출하지 마',
                     '두 번째 줄 3만 원 아니 5만 원 제출은 하지 마'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual(fields(r), ('set_amount', 2, 50000, True))
                self.assertTrue(r.submit_forbidden)

    def test_every_prefix_of_guarded_correction_never_submits(self):
        text = '두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마'
        for end in range(len(text) + 1):
            for final in (True, False):
                with self.subTest(end=end, final=final):
                    self.assertNotEqual(classify(text[:end], final=final).kind, 'submit')

    def test_submit_request(self):
        for text in ('이 한 건 제출해 줘', '제출해 줘', '이거 제출해 주세요'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.amount), ('submit', None, None))

    def test_acknowledgements_hold(self):
        for text in ('네', '응', '예', '좋아', '네.'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).reason, 'acknowledgement')

    def test_negations_hold(self):
        for text in ('굵게 하지 마', '제출하지 마', '제출 안 해도 돼', '금액 바꾸지 마', '멈추지 마',
                     '되돌리지 마', '5만 원으로 바꾸지 말아 줘', '굵게 하지 말고 기울여 줘', '제출하지 말고 제출해 줘'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'hold')

    def test_unsupported_commands_with_corrections_hold(self):
        for text in ('다운로드 폴더 열어 줘. 아니 문서 폴더로', '다운로드 폴더 열어 줘', '폴더 열어 줘 아니 5만 원',
                     '5만 원 아니 제출해 줘', '아니 되돌려 줘', '3만 원 아니 굵게 해 줘'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual(r.kind, 'hold')
                self.assertNotIn(r.kind, EFFECTFUL_KINDS)


class RowSubmitAndLocateTests(unittest.TestCase):
    def test_row_submit_request(self):
        for text in ('두 번째 줄 제출해 줘', '두 번째 행을 제출해 줘', '2번 행 제출', '두 번째 줄만 제출해 줘',
                     '2행 제출해 주세요', '둘째 줄 제출하자'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.amount, r.corrected), ('submit', 2, None, False))

    def test_row_submit_rejections(self):
        for text in ('두 번째 줄 제출해 줘?', '두 번째 줄 제출 안 해', '두 번째 줄 제출하지 말아 줘 제출해 줘',
                     '두 번째 줄 5만 원 제출해 줘', '두 번째 줄 금액을 5만 원으로 바꾸고 제출해 줘',
                     '아니 두 번째 줄 제출해 줘', '두 번째 줄 3만 원 아니 두 번째 줄 제출', '두 번째 줄 제출해 줘 아니',
                     '두 번째 세 번째 줄 제출해 줘', '두 줄 제출해 줘', '0번 행 제출', '두 번째 줄 제출 버튼'):
            with self.subTest(text=text):
                self.assertNotEqual(classify(text).kind, 'submit')
        r = classify('두 번째 줄 제출하지 마')
        self.assertEqual((r.kind, r.row, r.submit_forbidden), ('locate', 2, True))
        self.assertEqual(classify('두 번째 줄 제출해 줘', final=False).kind, 'hold')

    def test_row_field_is_location_only(self):
        for text in ('두 번째 줄 금액', '두 번째 줄 금액을', '두 번째 줄의 금액', '2행 금액 보여 줘'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.amount), ('locate', 2, None))

    def test_row_lookup_questions_locate_row(self):
        for text in ('두 번째 줄 금액 어디야?', '두 번째 줄 금액 칸 찾아 줘', '두 번째 행을 보여 줘',
                     '이 표의 두 번째 줄을 찾아 줘', '이 표의 두 번째 줄 금액 어디야', '2번째 줄 금액칸이 어디야',
                     '두번째줄금액어디야', '둘째 줄 금액 입력칸 찾아 줘'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.amount, r.query, r.submit_forbidden),
                                 ('locate', 2, None, '', False))
                p = classify(text, final=False)
                self.assertEqual((p.kind, p.reason, p.row, p.amount), ('hold', 'partial', 2, None))

    def test_ordinal_amount_lookup_without_row_noun(self):
        # Apple dictation drops "줄": "두 번째 줄 금액 어디야?" -> "두 번째 금액 어디야?".
        for text in ('두 번째 금액 어디야?', '둘째 금액을 보여 주세요', '2번째 금액 칸 찾아 줘', '두번째 금액이 어디야',
                     '두 번째 금액 필드 찾아 줘'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.amount, r.query), ('locate', 2, None, ''))
                p = classify(text, final=False)
                self.assertEqual((p.kind, p.row, p.amount), ('hold', 2, None))
        for text in ('세 번째 금액 어디야 아니 5만 원', '세 번째 금액 어디야? 아니, 5만 원으로 바꿔 줘', '두 번째 금액 5만 원으로 바꿔 줘',
                     '두 번째 금액 제출해 줘', '두 번째 금액 어디야 제출해 줘', '두 번째 금액 오만 원 입력해 줘', '두 번째 금액',
                     '두 번째 금액 어디야 아니 오른쪽'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertEqual((r.kind, r.amount), ('hold', None))
        for text in ('두 번째 어디야', '두 번째 가격 어디야', '두 번째 금액 버튼 어디야', '둘째주 금액 어디야',
                     '1 2번째 금액 어디야', '둘째주'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.query), ('hold', None, ''))
        # R3: "the second button" is a read-only control-kind locate, never a row, amount or write.
        r = classify('두 번째 버튼 어디야')
        self.assertEqual((r.kind, r.row, r.amount, r.query, r.role, r.ordinal, r.position, r.role_label,
                          r.relative, r.deictic, r.effectful),
                         ('locate', None, None, '', 'button', 2, '', '', False, False, False))
        # Not an ordinal: at most the existing read-only label search, never a row.
        r = classify('두 번 금액 어디야')
        self.assertEqual((r.kind, r.row, r.amount), ('locate', None, None))

    def test_bare_direction_only_after_correction(self):
        for text, code in (('아니 오른쪽', 'right'), ('그거 말고 왼쪽', 'left'), ('아니, 위', 'up'), ('아니 오른쪽 거', 'right')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.query, r.relative, r.corrected), ('locate', code, True, True))
        for text in ('오른쪽', '왼쪽', '아니', '3만 원 아니 오른쪽', '아니 오른쪽 제출해 줘', '아니 오른쪽으로',
                     '두 번째 줄 3만 원 아니 왼쪽', '제출해 줘 아니 오른쪽', '아니 오른쪽 아니'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'hold')

    def test_row_lookup_never_guesses_or_writes(self):
        for text in ('두 번째 줄 제출 버튼 어디야', '두 번째 줄 제출 버튼 찾아 줘', '그 표의 두 번째 줄 찾아 줘',
                     '저 창의 두 번째 줄 금액 어디야', '두 번째 줄 굵게 버튼 어디야', '1 2번 줄 금액 어디야',
                     '1~2번 줄 금액 찾아 줘', '두 번째 줄 오 만 원 어디야'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertEqual((r.kind, r.row, r.amount, r.query), ('hold', None, None, ''))
        for text in ('두 번째 줄 금액 어디야? 아니 5만 원', '두 번째 줄 금액 어디야 제출해 줘',
                     '두 번째 줄 금액 어디야 5만 원으로 바꿔 줘', '두 번째 줄 금액 어디야?'):
            with self.subTest(text=text):
                self.assertNotIn(classify(text).kind, EFFECTFUL_KINDS)
        # Existing writes/submits are unchanged.
        self.assertEqual(fields(classify('두 번째 줄 금액을 30,000원')), ('set_amount', 2, 30000, False))
        self.assertEqual(classify('두 번째 줄 제출해 줘').row, 2)
        self.assertEqual(classify('제출 버튼 위치만 보여 줘').query, '제출')

    def test_synthetic_inputs(self):
        self.assertEqual(fields(classify('두 번째 줄 금액을 30,000원')), ('set_amount', 2, 30000, False))
        r = classify('금액은 제출 하지 마')
        self.assertEqual((r.kind, r.submit_forbidden), ('hold', True))
        for text in ('아니', '런치', '금액은 제출 하지 마'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertEqual((r.kind, r.amount), ('hold', None))


class AmountTests(unittest.TestCase):
    def test_valid_amounts(self):
        cases = {'30000원': 30000, '30,000원': 30000, '1,234,567원': 1234567, '3만원': 30000, '3만 원': 30000,
                 '3만 5천 원': 35000, '3만5000원': 35000, '만 원': 10000, '천 원': 1000, '오만': 50000,
                 '십오만 삼천 원': 153000, '1,500만 원': 15000000, '2억 3천만 원': 230000000, '3천5백 원': 3500,
                 '일만 원': 10000}
        for text, won in cases.items():
            with self.subTest(text=text):
                self.assertEqual(fields(classify('금액을 ' + text + '으로 바꿔 줘')), ('set_amount', None, won, False))

    def test_parse_won_rejects_malformed(self):
        for amount, has_won in (('3.5만', True), ('3.', True), ('3,00', True), (',300', True), ('300,', True),
                                ('1,2345', True), ('05', True), ('0', True), ('3', False), ('오', False),
                                ('3만만', True), ('3억5만3억', True), ('1억만', True), ('3만5', True), ('삼만오', True),
                                ('15백', True), ('이삼', True), ('99999억', True), ('만억', True)):
            with self.subTest(amount=amount):
                self.assertIsNone(parse_won(amount, has_won=has_won))

    def test_malformed_amount_utterances_hold(self):
        for text in ('금액을 3.5만 원으로 바꿔 줘', '금액을 3.', '금액을 -5만 원으로 바꿔 줘', '금액을 마이너스 5만 원으로',
                     '금액을 −50000원으로', '금액을 3,00원으로 바꿔 줘', '금액을 50달러로 바꿔 줘', '금액을 $50로 바꿔 줘',
                     '금액을 ₩50,000으로 바꿔 줘', '금액을 30000으로 바꿔 줘', '금액을 0원으로 바꿔 줘',
                     '금액을 한 3만 원으로 바꿔 줘', '금액을 3만 원 정도로 바꿔 줘', '금액을 3만 원이나 5만 원으로',
                     '금액을 3만 원 5만 원으로', '금액이 이만 원이야?', '두 번째 줄 3, 아니 5만 원',
                     '금액을 10000000000000원으로 바꿔 줘', '금액을 3만 5원으로 바꿔 줘', '금액을 3.5'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.amount), ('hold', None))

    def test_unanchored_amount_holds(self):
        self.assertEqual(classify('5만 원').reason, 'unanchored_amount')
        self.assertEqual(fields(classify('5만 원 입력해 줘')), ('set_amount', None, 50000, False))

    def test_rows(self):
        for text, row in (('두 번째 줄 3만 원', 2), ('2번째 줄 3만 원', 2), ('2행 3만 원', 2), ('둘째 줄 3만 원', 2),
                          ('첫 번째 줄의 금액을 3만 원으로 바꿔 줘', 1), ('열 번째 행 3만 원', 10), ('12번 줄 3만 원', 12)):
            with self.subTest(text=text):
                self.assertEqual(fields(classify(text)), ('set_amount', row, 30000, False))
        self.assertEqual((classify('세 번째 줄').kind, classify('세 번째 줄').row), ('locate', 3))
        for text in ('0번째 줄 3만 원', '두 번째 3만 원', '100번째 줄 3만 원', '2줄 3만 원', '두째 줄 3만 원'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'hold')

    def test_row_correction_keeps_or_replaces_row(self):
        self.assertEqual(fields(classify('두 번째 줄 3만 원 아니 세 번째 줄 3만 원')), ('set_amount', 3, 30000, True))
        self.assertEqual(fields(classify('3만 원 말고 5만 원')), ('set_amount', None, 50000, True))
        self.assertEqual(fields(classify('두 번째 줄 3만 원 아니 4만 원 아니 5만 원')), ('set_amount', 2, 50000, True))
        self.assertEqual(classify('두 번째 줄 3만 원 아니 세 번째 줄').kind, 'hold')
        self.assertEqual(classify('두 번째 줄 3.5만 원 아니 5만 원').kind, 'hold')


class OtherKindTests(unittest.TestCase):
    def test_stop_and_undo_are_standalone(self):
        for text in ('그만', '멈춰', '멈춰 줘', '중지', '아니 그만'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'stop')
        for text in ('되돌려 줘', '실행 취소', '실행 취소해 줘'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'undo')
        for text in ('취소', '취소해 줘', '그만큼 넣어 줘', '되돌려 줘 그리고 제출해 줘', '되돌려 줄래?'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'hold')

    def test_flow_requires_exact_saved_name(self):
        flows = ['월말 정산', '보고서 플로우']
        r = classify('월말 정산 플로우 실행해 줘', flows=flows)
        self.assertEqual((r.kind, r.flow_name), ('flow', '월말 정산'))
        self.assertEqual(classify('보고서 플로우 실행해 줘', flows=flows).flow_name, '보고서 플로우')
        self.assertEqual(classify('월말정산 플로우 시작해 줘', flows=flows).kind, 'flow')
        for text, fl in (('월말 플로우 실행해 줘', flows), ('월말 정산 플로우 실행해 줘', ()),
                         ('월말 정산 플로우 실행해 줘', '월말 정산'), ('월말 정산 플로우 실행해 줘', ['월말 정산', '월말정산']),
                         ('월말 정산 실행해 줘', flows), ('월말 정산 플로우 실행하지 마', flows),
                         ('월말 정산 플로우 실행해 줄래?', flows)):
            with self.subTest(text=text, flows=fl):
                self.assertEqual(classify(text, flows=fl).kind, 'hold')

    def test_questions_never_effectful(self):
        for text in ('제출해?', '금액을 5만 원으로 바꿔 줘?', '되돌려?'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).reason, 'question')

    def test_caption_artifacts_hold(self):
        for text in ('자막 제공 및 자막 편집', '[음악]', '(박수)', '시청해 주셔서 감사합니다', '♪ 제출해 줘'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).reason, 'caption_artifact')

    def test_a_paging_button_is_not_a_step_from_focus(self):
        for text in ('다음 버튼', '이전 버튼', '다음 버튼이야', '제출하지 마 다음 버튼'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertEqual((r.kind, r.relative, r.query), ('hold', False, ''))
        self.assertEqual((classify('다음 버튼 어디야').query, classify('다음 버튼 어디야').relative), ('다음', False))
        for text, code in (('아니, 다음 버튼', 'next'), ('그 다음 버튼', 'next'), ('다음 거', 'next'),
                           ('이전 항목', 'previous'), ('오른쪽 버튼', 'right'), ('옆 버튼', 'adjacent')):
            with self.subTest(text=text):
                self.assertEqual((classify(text).query, classify(text).relative), (code, True))

    def test_a_find_question_may_name_a_filtered_word(self):
        for text, query in (('알림 설정 어디야', '알림 설정'), ('구독 버튼 어디야', '구독'), ('자막 버튼 찾아줘', '자막'),
                            ('Wi-Fi 어디야', 'wi-fi'), ('다시 보지 않기 어디야', '다시 보지 않기'),
                            ('저장하지 않음 버튼 어디야?', '저장하지 않음'), ('방해 금지 모드 보여줘', '방해 금지 모드')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.query, r.relative, r.row, r.amount), ('locate', query, False, None, None))
                self.assertEqual(classify(text, final=False).reason, 'partial')

    def test_filters_stay_for_everything_but_a_find_question(self):
        for text, reason in (
                ('자막 제공 및 자막 편집', 'caption_artifact'), ('구독과 좋아요 알림 설정', 'caption_artifact'),
                ('구독 제출해 줘', 'caption_artifact'), ('자막 두 번째 줄 5만 원으로 바꿔 줘', 'caption_artifact'),
                ('[음악] 저장 어디야', 'caption_artifact'), ('(박수) 저장 찾아줘', 'caption_artifact'),
                ('시청해 주셔서 감사합니다 저장 찾아줘', 'caption_artifact'), ('아니 구독 버튼 어디야', 'caption_artifact'),
                ('금액 -5만 원 어디야', 'malformed_amount'), ('두 번째 줄 -5만 원 보여줘', 'malformed_amount'),
                ('두 번째 줄 -5만 원으로 바꿔 줘', 'malformed_amount'), ('금액-제출해 줘', 'unsupported'),
                ('저장 버튼 찾지 마', 'negated'), ('저장 누르지 말고 취소 찾아줘', 'negated'),
                ('제출하지 않고 저장 보여줘', 'negated'), ('저장 못해 취소 어디야', 'negated'),
                ('제출 금지', 'negated'), ('제출하지 않기', 'negated'), ('두 번째 줄 5만 원으로 바꾸지 않기', 'negated')):
            with self.subTest(text=text):
                self.assertEqual((classify(text).kind, classify(text).reason), ('hold', reason))

    def test_no_find_question_becomes_effectful(self):
        words = ('구독', '자막', '알림 설정', 'wi-fi', '하지 않기', '금지', '-')
        effects = ('제출해 줘', '두 번째 줄 제출해 줘', '금액을 5만 원으로 바꿔 줘', '두 번째 줄 5만 원', '되돌려 줘',
                   '맨 위로 스크롤해 줘', '월말 플로우 실행해 줘')
        for word, effect, end in ((w, e, z) for w in words for e in effects for z in ('어디야', '찾아줘', '보여줘', '')):
            for text in (f'{word} {effect} {end}', f'{effect} {word} {end}', f'{word} {end} {effect}',
                         f'{word} {end} 아니 {effect}'):
                with self.subTest(text=text):
                    self.assertFalse(classify(text, flows=['월말']).effectful)

    def test_submit_conflicts_hold(self):
        for text in ('제출해 줘. 제출하지 마', '제출하지 마 제출해 줘', '5만 원 입력하고 제출해 줘',
                     '금액을 5만 원으로 바꿔 줘. 제출해 줘', '두 건 제출해 줘'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'hold')

    def test_whitespace_and_width_variants(self):
        self.assertEqual(fields(classify('  두번째줄   ３만원  ')), ('set_amount', 2, 30000, False))
        self.assertEqual(classify('제출해줘').kind, 'submit')
        self.assertEqual(classify('제​출해 줘').reason, 'malformed_text')
        nfd = unicodedata.normalize('NFD', '두 번째 줄 제출해 줘')
        self.assertEqual((classify(nfd).kind, classify(nfd).row), ('submit', 2))


class SplitAndMalformedTests(unittest.TestCase):
    def test_canonical_numbers_and_unit_spaces_still_work(self):
        for text, expected in (('금액을 3만 5천 원으로 바꿔 줘', 35000), ('금액을 십오만 삼천 원으로 바꿔 줘', 153000),
                               ('금액을 30,000원으로 바꿔 줘', 30000), ('금액을 1,234,567원으로 바꿔 줘', 1234567),
                               ('금액을 2억 3천만 원으로 바꿔 줘', 230000000), ('금액을 30000 원으로 바꿔 줘', 30000),
                               ('5만 원으로 해 줘', 50000), ('이만 원으로 해 줘', 20000), ('만 원으로 해 줘', 10000)):
            with self.subTest(text=text):
                self.assertEqual((classify(text).kind, classify(text).amount), ('set_amount', expected))
        self.assertEqual(fields(classify('두 번째 줄 이만 원')), ('set_amount', 2, 20000, False))
        self.assertEqual(fields(classify('12번 줄 제출해 줘'))[:2], ('submit', 12))

    def test_split_or_ranged_numbers_hold(self):
        for text in ('금액을 1~2만 원으로 바꿔 줘', '금액을 1 - 2만 원', '금액을 3:5만 원으로 바꿔 줘', '금액을 3·5만 원으로',
                     '금액을 3 3만 원으로 바꿔 줘', '금액을 30000 50000원으로 바꿔 줘', '두 번째 줄 3 3만 원',
                     '1 2번 줄 제출해 줘', '1~2번 줄 제출해 줘', '1~2번 줄 3만 원', '1 2번 줄', '금액을 오 만 원으로 바꿔 줘',
                     '금액을 삼 천 원으로 바꿔 줘', '오, 만 원으로 바꿔 줘', '금액을 3/5만 원'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertEqual((r.kind, r.amount), ('hold', None))

    def test_unit_ended_ranges_and_separated_compounds_hold(self):
        seps = ('~', '～', '/', ':', '·', '。', '…', '-', ' ~ ', ', ', ',', '.', ' ')
        pairs = (('3천', '5만'), ('5천', '3만'), ('천', '2만'), ('삼천', '오만'), ('3만', '5만'), ('3백', '2천'))
        for (a, b), sep in ((p, s) for p in pairs for s in seps):
            for text in (f'금액을 {a}{sep}{b} 원으로 바꿔 줘', f'두 번째 줄 {a}{sep}{b} 원', f'아니, {a}{sep}{b} 원'):
                for final in (True, False):
                    with self.subTest(text=text, final=final):
                        r = classify(text, final=final)
                        self.assertEqual((r.kind, r.amount), ('hold', None))
        for text in ('두 번째 줄 3천~5만 원 제출해 줘', '3천~5만 원 입력해 줘', '2번 줄 3천~5만 원'):
            with self.subTest(text=text):
                self.assertNotIn(classify(text).kind, EFFECTFUL_KINDS)

    def test_natural_row_object_input_phrasing(self):
        for text in ('두 번째 줄에 오만 원을 입력해 주세요', '두 번째 줄 오만 원을 입력해 주세요',
                     '두 번째 줄에 금액 오만 원 입력해 줘', '두 번째 줄 금액 오만 원을 넣어 줘',
                     '두 번째 줄에 5만 원을 적어 줘', '2행에 50,000원을 입력해 줘'):
            with self.subTest(text=text):
                self.assertEqual(fields(classify(text)), ('set_amount', 2, 50000, False))
                self.assertEqual(classify(text, final=False).kind, 'hold')
        for text in ('오만 원을', '두 번째 줄에 오만 원을', '두 번째 줄 오만 원을 바꿔 줘', '두 번째 줄 오만 원을 해 줘',
                     '두 번째 줄 오만 원을으로 입력해 줘', '두 번째 줄에 오만 원을 입력하지 마', '두 번째 줄에 오만 원을 입력해 줘?',
                     '두 번째 줄에 3천~5만 원을 입력해 줘', '두 번째 줄에 3천 5만 원을 입력해 줘', '두 번째 줄에 제출해 줘',
                     '두 번째 줄에 오만 원을 입력하고 제출해 줘', '저 줄에 오만 원을 입력해 줘', '두 번째 칸에 오만 원을 입력해 줘'):
            with self.subTest(text=text):
                self.assertNotIn(classify(text).kind, EFFECTFUL_KINDS)

    def test_particle_or_bare_unit_is_never_an_amount(self):
        # STT may drop "오" and "원": "두 번째 줄 오만 원 입력해 줘" -> "두 번째 줄만 입력해 줘".
        for text in ('두 번째 줄만 입력해 줘', '두 번째 줄만', '두 번째 줄만 바꿔 줘', '두 번째 줄 금액만 바꿔 줘',
                     '금액만 수정해 줘', '금액만', '금액은 만', '두 번째 줄에만 입력해 줘', '2행만 넣어 줘',
                     '금액을 천으로 바꿔 줘', '두 번째 줄 억 넣어 줘', '두 번째 줄 천만 넣어 줘', '아니 만', '아니, 금액만',
                     '두 번째 줄 3만 원 아니 금액만', '두 번째 줄 금액만 원으로', '두 번째 줄 금액을 만으로 바꿔 줘'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertEqual((r.kind, r.amount), ('hold', None))

    def test_explicit_man_amounts_still_valid(self):
        for text, row in (('두 번째 줄 만 원 입력해 줘', 2), ('두 번째 줄 1만 입력해 줘', 2), ('두 번째 줄에 만 원을 입력해 줘', 2),
                          ('금액을 만 원으로 바꿔 줘', None), ('금액을 10,000원으로 바꿔 줘', None), ('아니, 만 원', None)):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.amount), ('set_amount', row, 10000))
        self.assertEqual(classify('두 번째 줄 천만 원 넣어 줘').amount, 10000000)
        r = classify('두 번째 줄만 제출해 줘')
        self.assertEqual((r.kind, r.row, r.amount), ('submit', 2, None))
        self.assertEqual(classify('두 번째 줄만 제출해 줘', final=False).kind, 'hold')

    def test_stop_short_forms(self):
        for text in ('중단', '중단해', '중단해 줘', '중단해 주세요', '멈춰 주세요'):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'stop')
                self.assertEqual(classify(text, final=False).kind, 'stop')
        for text in ('중단하지 마', '작업 중단해 줘', '중단 말고 제출해 줘', '중단해 줄래'):
            with self.subTest(text=text):
                self.assertNotEqual(classify(text).kind, 'stop')
                self.assertNotIn(classify(text).kind, EFFECTFUL_KINDS)

    def test_compounds_without_separators_still_parse(self):
        for text, won in (('금액을 3만 5천 원으로 바꿔 줘', 35000), ('금액을 십오만 삼천 원으로 바꿔 줘', 153000),
                          ('금액을 2억 3천만 원으로 바꿔 줘', 230000000), ('금액을 3천5백 원으로 바꿔 줘', 3500),
                          ('금액을 1,500만 원으로 바꿔 줘', 15000000), ('금액을 30,000원으로 바꿔 줘', 30000),
                          ('금액을 3천 원으로 바꿔 줘', 3000)):
            with self.subTest(text=text):
                self.assertEqual(classify(text).amount, won)
        self.assertEqual(fields(classify('두 번째 줄 3만 원… 아니, 5만 원. 제출하지 마')), ('set_amount', 2, 50000, True))
        self.assertEqual(fields(classify('두 번째 줄 3천 원, 아니 5천 원')), ('set_amount', 2, 5000, True))

    def test_partials_do_not_preview_open_numbers(self):
        for text in ('두 번째 줄 3천~', '두 번째 줄 3천 ~', '두 번째 줄 3천/', '두 번째 줄 3천 5', '두 번째 줄 3천~5',
                     '두 번째 줄 3만 원,', '금액을 삼천~', '금액을 3천…'):
            with self.subTest(text=text):
                r = classify(text, final=False)
                self.assertEqual((r.kind, r.amount), ('hold', None))
        self.assertEqual(classify('두 번째 줄 3천', final=False).amount, 3000)
        self.assertEqual(classify('두 번째 줄 3만 5천', final=False).amount, 35000)

    def test_enough_idiom_never_sets_amount(self):
        for text in ('이만 해', '이만 해 줘', '일만 해', '만 해 줘', '이만해', '아니 이만', '아니, 이만 해',
                     '3만 원 아니 이만', '이만 하자', '그만 이만 해'):
            with self.subTest(text=text):
                self.assertNotIn(classify(text).kind, EFFECTFUL_KINDS)

    def test_broken_hangul_and_format_characters_hold(self):
        for text in ('제출ㅎㅐ ㅈㅝ',     # compatibility jamo
                     '제출\ud800해 줘',           # lone surrogate
                     '제출해� 줘',           # replacement char
                     '제출ㅤ해 줘',           # Hangul filler
                     '제출해̈ 줘',           # combining mark
                     '삼ᄆ만 원 입력해 줘',  # conjoining jamo
                     '제출​해 줘',           # zero-width space
                     '제출­해 줘',           # soft hyphen
                     '제출해 줘',           # private use
                     '제출\x07해 줘',             # control
                     '금액을 3​5만 원으로 바꿔 줘'):
            with self.subTest(text=ascii(text)):
                self.assertEqual(classify(text).kind, 'hold')

    def test_quoted_commands_never_act(self):
        for text in ('"제출해 줘"', "'두 번째 줄 제출해 줘'", '“금액을 5만 원으로 바꿔 줘”', '「되돌려 줘」',
                     "'월말 정산' 플로우 실행해 줘"):
            with self.subTest(text=text):
                self.assertEqual(classify(text, flows=['월말 정산']).reason, 'quoted')
        self.assertEqual(classify('"굵게" 버튼 어디야').kind, 'locate')


class PartialAndSafetyTests(unittest.TestCase):
    def test_partial_never_effectful_but_previews(self):
        r = classify('두 번째 줄 3만', final=False)
        self.assertEqual((r.kind, r.reason, r.row, r.amount), ('hold', 'partial', 2, 30000))
        r = classify('굵게 버튼 어디야', final=False)
        self.assertEqual((r.kind, r.query), ('hold', '굵게'))
        self.assertEqual(classify('그만', final=False).kind, 'stop')
        for text in ('두 번째 줄 금액', '두 번째 줄 금액을', '두 번째 줄 금액을 30,0', '두 번째 줄 제출해 줘',
                     '두 번째 줄 제출하'):
            with self.subTest(text=text):
                r = classify(text, final=False)
                self.assertEqual((r.kind, r.reason, r.row, r.amount), ('hold', 'partial', 2, None))
        for text in ('두 번째 줄 3만 원 아니', '아니 두 번째 줄', '두 번째 줄 제출 안 해'):
            with self.subTest(text=text):
                self.assertIsNone(classify(text, final=False).row)
        for text in ('제출해 줘', '되돌려 줘', '금액을 5만 원으로 바꿔 줘'):
            with self.subTest(text=text):
                r = classify(text, final=False)
                self.assertEqual(r.kind, 'hold')
                self.assertFalse(r.effectful)
        self.assertEqual(classify('월말 정산 플로우 실행해 줘', final=False, flows=['월말 정산']).flow_name, '')

    def test_only_true_is_final(self):
        self.assertEqual(classify('제출해 줘', final=1).kind, 'hold')

    def test_incomplete_correction_drops_stale_preview(self):
        r = classify('두 번째 줄 3만 원… 아니', final=False)
        self.assertEqual((r.kind, r.row, r.amount), ('hold', None, None))
        r = classify('두 번째 줄 3만 원… 아니', final=True)
        self.assertEqual((r.kind, r.reason, r.amount), ('hold', 'incomplete_correction', None))

    def test_prefixes_of_examples_never_effectful_when_partial(self):
        examples = ['이 한 건 제출해 줘', '되돌려 줘', '금액을 십오만 삼천 원으로 바꿔 줘',
                    '두 번째 줄 3만 원… 아니, 5만 원. 제출하지 마']
        for text in examples:
            for end in range(len(text) + 1):
                self.assertNotIn(classify(text[:end], final=False).kind, EFFECTFUL_KINDS)

    def test_repr_hides_raw_text(self):
        r = classify('비밀라벨 메뉴 어디야')
        self.assertEqual(r.query, '비밀라벨 메뉴')
        self.assertNotIn('비밀라벨', repr(r))
        self.assertNotIn('비밀라벨', str(r))
        f = classify('비밀흐름 플로우 실행해 줘', flows=['비밀흐름'])
        self.assertNotIn('비밀흐름', repr(f))
        self.assertIn("'right'", repr(classify('오른쪽 거')))

    def test_invalid_inputs_hold(self):
        for value in (None, 3, b'\xec\xa0\x9c\xec\xb6\x9c', ['제출해 줘']):
            self.assertEqual(classify(value).reason, 'invalid_input')
        self.assertEqual(classify('제출해 줘 ' * 50).reason, 'too_long')
        self.assertEqual(classify('').reason, 'empty')
        self.assertEqual(classify(' ... ').reason, 'empty')

    def test_intent_is_frozen_and_validated(self):
        r = classify('제출해 줘')
        with self.assertRaises(dataclasses.FrozenInstanceError):
            r.kind = 'hold'
        with self.assertRaises(ValueError) as ctx:
            LiveIntent('delete')
        self.assertNotIn('delete', str(ctx.exception))

    def test_random_text_never_raises_and_rarely_acts(self):
        rng = random.Random(1216)
        alphabet = list('제출해줘아니만원천백십오삼이일두번째줄금액을로바꿔 ,.?!-…3507그만되돌려말고옆에거어디야') + ['​', '\x00']
        for _ in range(3000):
            text = ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
            for final in (True, False):
                r = classify(text, final=final)
                self.assertIn(r.kind, KINDS)
                if not final:
                    self.assertNotIn(r.kind, EFFECTFUL_KINDS)
                if r.kind == 'set_amount':
                    self.assertTrue(0 < r.amount < 10 ** 12)


if __name__ == '__main__':
    unittest.main()
