"""Haejo Live read-only control-kind locate ("두 번째 링크", "검색창", "find the last checkbox").

Real classifier, real selector and a real LiveSession over handcrafted synthetic AX rows.
Nothing here touches a real app, the helper, the screen or the microphone. A kind is
only ever located: never a row, an amount, a submit or a correction, and nothing is
ordered unless the whole window was read and its order is plain on screen.
"""
import json
import random
import unicodedata
import unittest

from haejo import live_runtime as lr
from haejo.live_intent import LiveIntent, classify
from haejo.live_screen import resolve

EPOCH = 'a' * 32
ARGS = lr.LiveArgs('com.example.Editor', 4242, 77, EPOCH)


def el(index, role, label, x, y, *, w=80, h=24, focused=False, enabled=True, identifier='', value='',
       binding=''):
    return {'index': index, 'role': role, 'label': label, 'identifier': identifier, 'frame': [x, y, w, h],
            'focused': focused, 'enabled': enabled, 'binding': binding, 'value': value}


def snapshot(items, *, complete=True):
    return {'epoch': EPOCH, 'pid': 4242, 'window_id': 77, 'window_frame': [0, 0, 1000, 800],
            'complete': complete, 'items': items}


def find(text, items, *, complete=True, final=True):
    candidate, reason = resolve(snapshot(items, complete=complete), classify(text, final=final))
    return (candidate.label if candidate else None), reason


def page():
    """A small mixed page: toolbar buttons, links in two lines, a form."""
    return [
        el(1, 'AXButton', '뒤로', 10, 10, w=40), el(2, 'AXButton', '앞으로', 60, 10, w=40),
        el(3, 'AXSearchField', '사이트 검색', 600, 10, w=200), el(4, 'AXButton', '공유', 900, 10, w=40),
        el(5, 'AXLink', '홈', 10, 60), el(6, 'AXLink', '도움말', 100, 60), el(7, 'AXLink', '소개', 190, 60),
        el(8, 'AXLink', '약관', 10, 90),
        el(9, 'AXTextField', '이름', 10, 200, w=300), el(10, 'AXTextArea', '메모', 10, 240, w=300, h=80),
        el(11, 'AXCheckBox', '동의', 10, 340), el(12, 'AXCheckBox', '광고 수신', 10, 370),
        el(13, 'AXRadioButton', '카드', 10, 420), el(14, 'AXRadioButton', '계좌', 100, 420),
        el(15, 'AXRadioButton', '현금', 190, 420),
        el(16, 'AXPopUpButton', '국가', 10, 470, w=120),
        el(17, 'AXButton', '도움말', 300, 600),
    ]


class GrammarTests(unittest.TestCase):
    def fields(self, text, final=True):
        r = classify(text, final=final)
        return r.kind, r.role, r.ordinal, r.position, r.role_label

    def test_requested_examples(self):
        for text, expected in (
                ('첫 번째 버튼 찾아줘', ('locate', 'button', 1, '', '')),
                ('검색창 어디야?', ('locate', 'search', None, '', '')),
                ('두 번째 링크 어디야?', ('locate', 'link', 2, '', '')),
                ('마지막 체크박스 보여줘', ('locate', 'checkbox', None, 'last', '')),
                ('맨 오른쪽 버튼 찾아줘', ('locate', 'button', None, 'rightmost', '')),
                ('첫 번째 입력란 어디 있어?', ('locate', 'text', 1, '', '')),
                ('검색 필드 찾아 줘', ('locate', 'search', None, '', '')),
                ('find the second button', ('locate', 'button', 2, '', '')),
                ('where is the search field', ('locate', 'search', None, '', '')),
                ('show me the last link', ('locate', 'link', None, 'last', '')),
                ('도움말 링크 찾아줘', ('locate', 'link', None, '', '도움말')),
                ('셋째 라디오 버튼 어디야', ('locate', 'radio', 3, '', '')),
                ('맨 위에 있는 링크 찾아줘', ('locate', 'link', None, 'top', '')),
                ('가장 왼쪽 체크박스 보여 주세요', ('locate', 'checkbox', None, 'leftmost', '')),
                ('제일 아래 드롭다운 어디야', ('locate', 'popup', None, 'bottom', '')),
                ('포커스된 입력란 어디야', ('locate', 'text', None, 'focused', '')),
                ("Where's the focused text field?", ('locate', 'text', None, 'focused', '')),
                ('Find the 3rd checkbox.', ('locate', 'checkbox', 3, '', '')),
                ('find the help link', ('locate', 'link', None, '', 'help')),
                ('이름 입력창 어디야', ('locate', 'text', None, '', '이름')),
                ('12번째 링크 어디야', ('locate', 'link', 12, '', ''))):
            with self.subTest(text=text):
                self.assertEqual(self.fields(text), expected)
                r = classify(text)
                self.assertIsNone(r.row)
                self.assertFalse(r.effectful or r.relative or r.deictic)

    def test_literal_name_is_kept_for_named_kinds(self):
        self.assertEqual(classify('검색창 어디야').query, '검색창')
        self.assertEqual(classify('도움말 링크 찾아줘').query, '도움말 링크')
        self.assertEqual(classify('두 번째 링크 어디야').query, '')

    def test_nfd_spacing_and_width_variants(self):
        base = self.fields('두 번째 링크 어디야')
        for text in (unicodedata.normalize('NFD', '두 번째 링크 어디야'), '두번째링크어디야', '두 번째  링크   어디 야',
                     '두 번째 링크, 어디야?'):
            with self.subTest(text=text):
                self.assertEqual(self.fields(text), base)
        self.assertEqual(self.fields('ＦＩＮＤ ＴＨＥ ＳＥＣＯＮＤ ＢＵＴＴＯＮ'), ('locate', 'button', 2, '', ''))
        self.assertEqual(self.fields('검 색 창 어디야'), self.fields('검색창 어디야'))

    def test_partial_carries_the_kind_but_is_never_effectful(self):
        for text in ('두 번째 링크 어디야', '검색창 어디', '마지막 체크박스 보여줘', 'show me the last link'):
            with self.subTest(text=text):
                p = classify(text, final=False)
                f = classify(text)
                if f.kind == 'locate':
                    self.assertEqual((p.kind, p.reason), ('hold', 'partial'))
                    self.assertEqual((p.role, p.ordinal, p.position, p.role_label),
                                     (f.role, f.ordinal, f.position, f.role_label))
                self.assertFalse(p.effectful)
                self.assertIsNone(p.amount)

    def test_r2_readings_are_unchanged(self):
        for text, query in (('저장 버튼 어디야', '저장'), ('버튼 어디야', '버튼'), ('검색 버튼 어디야', '검색'),
                            ('오른쪽 버튼 찾아줘', '오른쪽'), ('식비 칸이 어디야', '식비 칸'), ('Next 어디야', 'next')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.query, r.role), ('locate', query, ''))
        # "<이름> 입력란/입력칸" is now a text kind, but it keeps the whole name as said, which the
        # selector tries first: the R2 endpoint is kept (FieldNameTests below proves the picks).
        for text, query in (('식비 입력란 어디야', '식비 입력란'), ('식비 입력칸 찾아줘', '식비 입력칸')):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.query, r.role, r.role_label, r.ordinal, r.position, r.row, r.amount),
                                 ('locate', query, 'text', '식비', None, '', None, None))
                self.assertFalse(r.effectful)
        r = classify('두 번째 줄 금액 어디야')
        self.assertEqual((r.kind, r.row, r.role), ('locate', 2, ''))
        r = classify('둘째 줄 금액 입력칸 찾아 줘')
        self.assertEqual((r.kind, r.row, r.role), ('locate', 2, ''))
        self.assertEqual(classify('옆에 거').relative, True)
        self.assertEqual(classify('여기 어디야').deictic, True)

    def test_actions_negation_and_corrections_never_become_kinds(self):
        for text in ('첫 번째 버튼 누르지 마', '두 번째 링크 찾지 마', '체크박스 보여주지 마', '두 번째 체크박스 체크해줘',
                     '첫 번째 버튼 눌러줘', '첫 번째 입력란에 5만 원 넣어줘', '두 번째 버튼 제출해줘', '검색창에 고양이 입력해줘',
                     'click the second button', 'press the last button', "don't show the first button",
                     'do not find the second link', 'type into the search field', '아니 두 번째 링크 찾아줘',
                     '첫 번째 링크 어디야 아니 두 번째 링크 어디야', '두 번째 링크 어디야 제출해 줘',
                     '두 번째 링크 어디야 아니 5만 원', '마지막 버튼 어디야 그리고 눌러줘'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertNotEqual(r.kind, 'locate')
                    self.assertFalse(r.effectful)
                    self.assertIsNone(r.amount)
                    if r.kind != 'hold' or r.reason != 'partial':
                        self.assertEqual(r.role, '')

    def test_pointer_words_and_labeled_positions_are_held(self):
        for text in ('이 링크 어디야', '그 체크박스 찾아줘', '저 드롭다운 보여줘', '그 두 번째 버튼 어디야', '두 번째 도움말 링크 찾아줘',
                     '맨 오른쪽 저장 버튼 찾아줘', 'find this link', 'find the next link', 'show me the first help link',
                     'find the button'):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual(r.kind, 'hold')
                self.assertEqual(r.role, '')

    def test_intent_fields_are_validated_and_private(self):
        for bad in (dict(kind='set_amount', role='button'), dict(kind='submit', role='link', ordinal=1),
                    dict(kind='locate', ordinal=1), dict(kind='locate', role='button', ordinal=0),
                    dict(kind='locate', role='button', ordinal=True), dict(kind='locate', role='AXButton'),
                    dict(kind='locate', role='link', ordinal=1, position='last'),
                    dict(kind='locate', role='link', ordinal=1, role_label='도움말'),
                    dict(kind='locate', role='link', row=2), dict(kind='locate', role='link', relative=True),
                    dict(kind='locate', role='link', position='middle')):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    LiveIntent(**bad)
        self.assertNotIn('도움말', repr(classify('도움말 링크 찾아줘')))


class ResolverTests(unittest.TestCase):
    def test_reading_order_and_positions(self):
        items = page()
        for text, label in (('첫 번째 버튼 찾아줘', '뒤로'), ('두 번째 버튼 어디야', '앞으로'), ('find the second button', '앞으로'),
                            ('마지막 버튼 어디야', '도움말'), ('맨 오른쪽 버튼 찾아줘', '공유'),
                            ('두 번째 링크 어디야?', '도움말'), ('네 번째 링크 어디야', '약관'), ('show me the last link', '약관'),
                            ('첫 번째 입력란 어디 있어?', '사이트 검색'), ('두 번째 입력란 어디야', '이름'),
                            ('마지막 체크박스 보여줘', '광고 수신'), ('맨 위 체크박스 어디야', '동의'),
                            ('셋째 라디오 버튼 어디야', '현금'), ('맨 왼쪽 라디오 버튼 어디야', '카드'),
                            ('드롭다운 어디야', '국가'), ('검색창 어디야?', '사이트 검색'), ('검색 필드 찾아 줘', '사이트 검색'),
                            ('where is the search field', '사이트 검색'), ('도움말 링크 찾아줘', '도움말')):
            with self.subTest(text=text):
                candidate, reason = resolve(snapshot(items), classify(text))
                self.assertEqual((candidate.label if candidate else None, reason), (label, 'located'))
                if label == '도움말' and '링크' in text:
                    self.assertEqual(candidate.role, 'AXLink')

    def test_order_is_stable_under_shuffled_input(self):
        rng = random.Random(1216)
        texts = ('두 번째 링크 어디야', '마지막 버튼 어디야', '맨 오른쪽 버튼 찾아줘', '첫 번째 입력란 어디야',
                 '셋째 라디오 버튼 어디야', '맨 아래 체크박스 어디야')
        expected = {text: find(text, page()) for text in texts}
        for _ in range(40):
            items = page()
            rng.shuffle(items)
            for text in texts:
                self.assertEqual(find(text, items), expected[text])

    def test_out_of_range_and_absent(self):
        self.assertEqual(find('다섯 번째 링크 어디야', page()), (None, 'not_found'))
        self.assertEqual(find('콤보 박스 어디야', [el(1, 'AXButton', 'OK', 10, 10)]), (None, 'not_found'))
        self.assertEqual(find('포커스된 입력란 어디야', page()), (None, 'not_found'))

    def test_exact_name_wins_over_the_kind(self):
        items = page() + [el(18, 'AXButton', '검색창', 400, 600)]
        candidate, reason = resolve(snapshot(items), classify('검색창 어디야'))
        self.assertEqual((candidate.role, candidate.label, reason), ('AXButton', '검색창', 'located'))
        # An exact name that is itself ambiguous is not passed over for the kind.
        items.append(el(19, 'AXLink', '검색창', 500, 600))
        self.assertEqual(find('검색창 어디야', items), (None, 'ambiguous'))

    def test_search_kind_needs_a_search_role_or_label(self):
        items = [el(1, 'AXTextField', 'Search docs', 10, 10, w=200), el(2, 'AXTextField', '이름', 10, 60, w=200),
                 el(3, 'AXTextField', 'Research notes', 10, 110, w=200)]
        self.assertEqual(find('검색창 어디야', items), ('Search docs', 'located'))
        self.assertEqual(find('where is the search box', items), ('Search docs', 'located'))
        self.assertEqual(find('검색창 어디야', items + [el(4, 'AXSearchField', '', 300, 10, w=100,
                                                         identifier='q')]), (None, 'ambiguous'))
        self.assertEqual(find('검색창 어디야', items[1:]), (None, 'not_found'))

    def test_role_label_is_exact_within_the_kind(self):
        items = page()
        self.assertEqual(find('도움말 링크 찾아줘', items + [el(18, 'AXLink', '도움말', 10, 700)]), (None, 'ambiguous'))
        self.assertEqual(find('도움말 링크 찾아줘', items + [el(18, 'AXLink', 'ＦＡＱ', 10, 700)])[0], '도움말')
        self.assertEqual(find('없는 링크 찾아줘', items), (None, 'not_found'))
        self.assertEqual(find('이름 입력창 어디야', items), ('이름', 'located'))
        self.assertEqual(find('find the help link', [el(1, 'AXLink', 'Help', 10, 10)]), ('Help', 'located'))

    def test_focused_element_of_the_kind(self):
        items = page()
        items[8] = el(9, 'AXTextField', '이름', 10, 200, w=300, focused=True)
        self.assertEqual(find('포커스된 입력란 어디야', items), ('이름', 'located'))
        self.assertEqual(find("where's the focused text field", items), ('이름', 'located'))
        self.assertEqual(find('포커스된 링크 어디야', items), (None, 'not_found'))
        items[0] = el(1, 'AXButton', '뒤로', 10, 10, w=40, focused=True)
        self.assertEqual(find('포커스된 입력란 어디야', items), (None, 'ambiguous'))

    def test_ties_overlaps_and_unclear_lines_refuse(self):
        two = [el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 10, 10)]
        self.assertEqual(find('첫 번째 링크 어디야', two), (None, 'ambiguous'))
        stacked = [el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 40, 12)]
        self.assertEqual(find('첫 번째 링크 어디야', stacked), (None, 'ambiguous'))
        # 5 of 24 points shared: neither one line nor two.
        unclear = [el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 200, 29)]
        self.assertEqual(find('첫 번째 링크 어디야', unclear), (None, 'ambiguous'))
        # A tall link beside two short lines bridges them.
        bridged = [el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 10, 50), el(3, 'AXLink', 'Tall', 200, 10, h=64)]
        self.assertEqual(find('두 번째 링크 어디야', bridged), (None, 'ambiguous'))
        column = [el(1, 'AXButton', 'A', 500, 10), el(2, 'AXButton', 'B', 500, 60)]
        self.assertEqual(find('맨 오른쪽 버튼 찾아줘', column), (None, 'ambiguous'))
        row = [el(1, 'AXButton', 'A', 10, 10), el(2, 'AXButton', 'B', 200, 10)]
        self.assertEqual(find('맨 위 버튼 어디야', row), (None, 'ambiguous'))
        self.assertEqual(find('버튼 어디야', row), (None, 'not_found'))    # bare 버튼 stays a literal name
        self.assertEqual(find('링크 어디야', [el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 10, 60)]),
                         (None, 'ambiguous'))
        # Lines that merely touch (2 of 24 points) are still two lines.
        touching = [el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 10, 32)]
        self.assertEqual(find('두 번째 링크 어디야', touching), ('B', 'located'))

    def test_hidden_and_partly_outside_members(self):
        skip = el(20, 'AXLink', '본문 바로가기', 0, 0, w=1, h=1)
        self.assertEqual(find('첫 번째 링크 어디야', page() + [skip]), ('홈', 'located'))
        clipped = el(21, 'AXLink', '더보기', 950, 790, w=80)
        self.assertEqual(find('첫 번째 링크 어디야', page() + [clipped]), (None, 'ambiguous'))

    def test_incomplete_snapshot_orders_nothing(self):
        for text in ('첫 번째 버튼 찾아줘', '마지막 링크 보여줘', '검색창 어디야', '도움말 링크 찾아줘', '포커스된 입력란 어디야',
                     'find the second button'):
            with self.subTest(text=text):
                self.assertEqual(find(text, page(), complete=False), (None, 'incomplete_snapshot'))
        # The R2 excerpt rule still finds a control literally named as said.
        self.assertEqual(find('검색창 어디야', [el(1, 'AXButton', '검색창', 10, 10)], complete=False),
                         ('검색창', 'located'))

    def test_pick_must_be_labeled_enabled_and_not_private(self):
        unlabeled = [el(1, 'AXButton', '', 10, 10, identifier='icon'), el(2, 'AXButton', '저장', 100, 10)]
        self.assertEqual(find('첫 번째 버튼 찾아줘', unlabeled), (None, 'unlabeled'))
        self.assertEqual(find('두 번째 버튼 찾아줘', unlabeled), ('저장', 'located'))   # still counted
        disabled = [el(1, 'AXButton', '저장', 10, 10, enabled=False)]
        self.assertEqual(find('첫 번째 버튼 찾아줘', disabled), (None, 'disabled'))
        for label in ('비밀번호', 'Password', '인증번호 입력', 'PIN', 'Card number', 'CVC'):
            with self.subTest(label=label):
                form = [el(1, 'AXTextField', label, 10, 10, w=200)]
                self.assertEqual(find('첫 번째 입력란 어디야', form), (None, 'private_field'))
        secure = [el(1, 'AXSecureTextField', '로그인', 10, 10, w=200), el(2, 'AXTextField', '이름', 10, 60, w=200)]
        self.assertEqual(find('첫 번째 입력란 어디야', secure), (None, 'private_field'))
        self.assertEqual(find('두 번째 입력란 어디야', secure), ('이름', 'located'))
        self.assertEqual(find('첫 번째 입력란 어디야', [el(1, 'AXTextField', 'Shipping address', 10, 10, w=200)]),
                         ('Shipping address', 'located'))

    def test_amount_field_located_with_its_row_but_not_bound(self):
        fields = [el(1, 'AXTextField', '식비 금액', 10, 10, w=120, identifier='food', value='18000', binding='b' * 64),
                  el(2, 'AXTextField', '교통비 금액', 10, 60, w=120, identifier='trip', binding='c' * 64)]
        candidate, reason = resolve(snapshot(fields), classify('두 번째 입력란 어디야'))
        self.assertEqual((candidate.label, candidate.row, reason), ('교통비 금액', 2, 'located'))

    def test_too_many_of_a_kind_is_not_ordered(self):
        links = [el(i, 'AXLink', f'L{i}', 10 + (i % 10) * 90, 10 + (i // 10) * 30, w=60) for i in range(201)]
        self.assertEqual(find('첫 번째 링크 어디야', links)[1], 'ambiguous')

    def test_tampered_intents_refuse(self):
        live = snapshot(page())

        class Fake:
            kind, query, row, amount, corrected, relative, deictic, spoken = \
                'locate', '', None, None, False, False, False, ''
            role, ordinal, position, role_label = 'link', 1, '', ''

        self.assertEqual(resolve(live, Fake())[0].label, '홈')
        for name, value in (('role', 'AXLink'), ('role', 7), ('ordinal', True), ('ordinal', 0), ('ordinal', 100),
                            ('position', 'middle'), ('row', 1), ('relative', True), ('deictic', True),
                            ('role_label', 3)):
            with self.subTest(name=name, value=value):
                bad = type('Bad', (Fake,), {name: value})()
                self.assertEqual(resolve(live, bad), (None, 'unsupported_intent'))
        stray = type('Stray', (Fake,), {'role': ''})()
        self.assertEqual(resolve(live, stray), (None, 'unsupported_intent'))
        for kind in ('set_amount', 'submit'):
            with self.subTest(kind=kind):
                write = type('Write', (Fake,), {'kind': kind, 'amount': 5000})()
                self.assertEqual(resolve(live, write), (None, 'unsupported_intent'))


def amount(index, label, y, **kw):
    return el(index, 'AXTextField', label, 10, y, w=120, identifier=f'amount-{index}', **kw)


def signup():
    """A Korean sign-up form (review D01/D19/D20) beside two expense amount fields (E14/E19)."""
    return [el(1, 'AXTextField', '이름', 10, 10, w=200), el(2, 'AXTextField', '이메일', 10, 50, w=200),
            el(3, 'AXTextArea', '자기소개', 10, 90, w=200, h=60), el(4, 'AXButton', '가입', 10, 170),
            amount(5, '식비 금액', 300), amount(6, '도서비 금액', 340)]


class FieldNameTests(unittest.TestCase):
    """"<이름> 입력란/입력칸/칸" for named fields, with the R2 amount alias kept strict."""

    def test_named_input_boxes_are_found(self):
        for text, label in (('이메일 입력란 어디야', '이메일'), ('이메일 입력칸 어디야', '이메일'), ('이름 입력란 찾아줘', '이름'),
                            ('이메일 입력창 어디야', '이메일'), ('자기소개 입력란 보여줘', '자기소개'),
                            ('도서비 금액 입력칸 찾아 줘', '도서비 금액'), ('식비 금액 칸 어디야', '식비 금액'),
                            ('식비 금액 입력란 어디야', '식비 금액'), ('식비 칸 어디야', '식비 금액')):
            with self.subTest(text=text):
                self.assertEqual(find(text, signup()), (label, 'located'))
                self.assertEqual(find(text, signup(), final=False), (label, 'preview'))

    def test_food_input_box_keeps_its_r2_endpoint(self):
        """'식비 입력란 어디야' picks exactly what R2 picked, or refuses as R2 did."""
        food, trip = amount(1, '식비 금액', 10), amount(2, '교통비 금액', 50)
        plain_food = el(3, 'AXTextField', '식비', 10, 90, w=200)
        for text in ('식비 입력란 어디야', '식비 입력칸 찾아줘'):
            with self.subTest(text=text):
                self.assertEqual(find(text, [food, trip]), ('식비 금액', 'located'))
                # The alias still wins over a field literally named by the stem, as in R2.
                self.assertEqual(find(text, [food, trip, plain_food]), ('식비 금액', 'located'))
                # Two fields of the alias name: ambiguous, never a fall back to the kind.
                self.assertEqual(find(text, [food, trip, plain_food, amount(4, '식비 금액', 130)]),
                                 (None, 'ambiguous'))
                # A control literally named as said and the alias disagree: ambiguous.
                self.assertEqual(find(text, [food, el(5, 'AXButton', text.split()[0] + ' ' + text.split()[1],
                                                    300, 10)]), (None, 'ambiguous'))
                # The alias is only trusted on a complete read.
                self.assertEqual(find(text, [food, trip], complete=False), (None, 'incomplete_snapshot'))
                self.assertEqual(find(text, [trip]), (None, 'not_found'))
                # New: with no "식비 금액", the text field named "식비" is the field meant, but only one.
                self.assertEqual(find(text, [trip, plain_food]), ('식비', 'located'))
                self.assertEqual(find(text, [trip, plain_food, el(6, 'AXTextField', '식비', 10, 200, w=200)]),
                                 (None, 'ambiguous'))
                candidate, _ = resolve(snapshot([food, trip]), classify(text))
                self.assertEqual((candidate.row, candidate.amount), (1, None))

    def test_amount_alias_stays_strict(self):
        two = signup() + [amount(7, '식비 금액', 380)]
        self.assertEqual(find('식비 금액 칸 어디야', two), (None, 'ambiguous'))
        self.assertEqual(find('금액 칸 어디야', signup()), (None, 'not_found'))
        # A stem without "금액" is never matched as a whole field name by the alias.
        self.assertEqual(find('가입 칸 어디야', signup()), (None, 'not_found'))
        self.assertEqual(find('식비 금액 칸 어디야', signup(), complete=False), (None, 'incomplete_snapshot'))

    def test_field_words_never_write(self):
        for text in ('이메일 입력란에 5000원 넣어줘', '식비 입력란 5000원으로 바꿔줘', '식비 금액 칸 5000원으로 바꿔줘',
                     '이메일 입력란 지워줘', '이메일 입력란 찾지 마'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertNotIn(r.kind, ('set_amount', 'submit', 'flow', 'scroll', 'locate'))
                    self.assertFalse(r.effectful)


class PrivateNameTests(unittest.TestCase):
    """A credential field is never pointed at, whatever route names it."""

    def form(self, label, role='AXTextField', **kw):
        return [el(1, role, label, 10, 10, w=200, **kw), el(2, 'AXTextField', '이름', 10, 60, w=200)]

    def test_exact_name_refuses_private_fields(self):
        for label, text in (('인증번호', '인증번호 어디야'), ('인증번호', '인증번호 입력란 어디야'), ('비밀번호', '비밀번호 어디야'),
                            ('비밀번호', '비밀번호 입력란 어디야'), ('비밀번호', '비밀번호 입력창 어디야'),
                            ('카드번호', '카드번호 입력칸 어디야'), ('Password', 'password 어디야'),
                            ('Verification code', 'verification code 어디야'), ('Security code', 'security code 어디야'),
                            ('인증코드', '인증코드 어디야'), ('OTP', 'OTP 어디야')):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    self.assertEqual(find(text, self.form(label), final=final), (None, 'private_field'))
                    self.assertIsNone(find(text, self.form(label), final=final, complete=False)[0])
        # "<이름> 칸" names the text field "<이름>" too, but never a private one.
        self.assertEqual(find('카드번호 칸 어디야', self.form('카드번호')), (None, 'private_field'))
        secure = self.form('로그인', role='AXSecureTextField')
        self.assertEqual(find('로그인 어디야', secure), (None, 'private_field'))

    def test_the_short_word_for_password_is_private(self):
        for label, text in (('비번', '비번 어디야'), ('새 비번', '새 비번 칸 어디야'), ('비번 확인', '비번 확인 어디야')):
            with self.subTest(label=label):
                self.assertEqual(find(text, self.form(label)), (None, 'private_field'))
        for label in ('장비번호', '설비번호', '준비 번호'):          # an equipment number is not one
            with self.subTest(label=label):
                self.assertEqual(find(f'{label} 어디야', self.form(label)), (label, 'located'))

    def test_pointer_focus_and_steps_refuse_private_fields(self):
        focused = self.form('인증번호', focused=True)
        self.assertEqual(find('여기 어디야', focused), (None, 'private_field'))
        beside = [el(1, 'AXButton', '인증 요청', 10, 10), el(2, 'AXTextField', '인증번호', 120, 10, w=200)]
        intent = classify('오른쪽 거')
        self.assertTrue(intent.relative)
        anchor, _ = resolve(snapshot(beside), classify('인증 요청 어디야'))
        self.assertEqual(resolve(snapshot(beside), intent, anchor=anchor), (None, 'private_field'))

    def test_ordinary_names_are_unchanged(self):
        self.assertEqual(find('인증번호 받기 어디야', [el(1, 'AXButton', '인증번호 받기', 10, 10)]),
                         ('인증번호 받기', 'located'))
        self.assertEqual(find('이름 어디야', self.form('인증번호')), ('이름', 'located'))
        self.assertEqual(find('메모 어디야', [el(1, 'AXTextField', '메모', 10, 10, w=200)]), ('메모', 'located'))
        self.assertEqual(find('식비 금액 어디야', [amount(1, '식비 금액', 10)]), ('식비 금액', 'located'))


def with_pointer(items, x, y, *, complete=True):
    return dict(snapshot(items, complete=complete), pointer=[x, y])


class PrivateTieTests(unittest.TestCase):
    """A credential field among the possible picks: private_field, never a tie, never a fallback."""

    CODE = '인증번호'

    def code(self, index, x, y, **kw):
        return el(index, 'AXTextField', self.CODE, x, y, w=200, **kw)

    def assert_private(self, text, items, **kw):
        for final in (True, False):
            with self.subTest(text=text, final=final):
                self.assertEqual(find(text, items, final=final, **kw), (None, 'private_field'))

    def test_duplicate_private_names_do_not_tell_their_count(self):       # P13, P14
        two = [self.code(1, 10, 10), self.code(2, 10, 60), el(3, 'AXButton', '확인', 10, 110)]
        for text in ('인증번호 어디야', '인증번호 입력창 어디야', '인증번호 입력란 어디야', '인증번호 칸 어디야'):
            self.assert_private(text, two)     # "<이름> 칸" also names a text field now: still never this one
        hidden = [self.code(1, 10, 10), self.code(2, 10, 5000)]          # one off screen: still a possible pick
        self.assert_private('인증번호 어디야', hidden)

    def test_a_private_member_is_never_dropped_for_a_public_one(self):
        mixed = [self.code(1, 10, 10), el(2, 'AXLink', self.CODE, 10, 60), el(3, 'AXButton', '확인', 10, 110)]
        self.assert_private('인증번호 어디야', mixed)
        self.assert_private('인증번호 어디야', list(reversed(mixed)))
        secure = [el(1, 'AXSecureTextField', '로그인', 10, 10, w=200), el(2, 'AXTextField', '로그인', 10, 60, w=200),
                  el(3, 'AXButton', '로그인', 10, 110)]
        self.assert_private('로그인 입력창 어디야', secure[:2])         # the kind's label route
        self.assert_private('로그인 어디야', secure)                    # the plain name route
        # The bare kind with a credential field among its members.
        self.assert_private('입력창 어디야', [self.code(1, 10, 10), el(2, 'AXTextField', '이메일', 10, 60, w=200)])

    def test_public_duplicates_stay_ambiguous_and_unrelated_private_fields_do_not_poison(self):
        public = [el(1, 'AXLink', '더 보기', 10, 10), el(2, 'AXLink', '더 보기', 10, 60), self.code(3, 10, 110)]
        self.assertEqual(find('더 보기 어디야', public), (None, 'ambiguous'))
        self.assertEqual(find('입력창 어디야', [el(1, 'AXTextField', '이메일', 10, 10, w=200),
                                            el(2, 'AXTextField', '이름', 10, 60, w=200)]), (None, 'ambiguous'))
        form = [el(1, 'AXTextField', '이메일', 10, 10, w=200), self.code(2, 10, 60), el(3, 'AXButton', '확인', 10, 110)]
        for text, label in (('이메일 어디야', '이메일'), ('이메일 입력란 어디야', '이메일'), ('확인 버튼 찾아줘', '확인'),
                            ('첫 번째 입력란 어디야', '이메일'), ('검색창 어디야', None)):
            with self.subTest(text=text):
                self.assertEqual(find(text, form)[0], label)
        self.assertEqual(find('인증번호 받기 어디야', [self.code(1, 10, 10), el(2, 'AXButton', '인증번호 받기', 220, 10)]),
                         ('인증번호 받기', 'located'))

    def test_a_step_tied_with_a_private_field_refuses(self):              # P11, P27
        email = el(1, 'AXTextField', '이메일', 10, 10, w=200, focused=True)
        # The code field and the button both start 26 points below: no step is told as a tie.
        self.assert_private('아래 거', [email, self.code(2, 10, 60), el(3, 'AXButton', '받기', 15, 60, w=60)])
        self.assert_private('아래 거', [email, self.code(2, 10, 60)])                 # the one below is private
        public_tie = [email, el(2, 'AXButton', 'A', 10, 60), el(3, 'AXButton', 'B', 15, 60, w=60)]
        self.assertEqual(find('아래 거', public_tie), (None, 'ambiguous'))
        # A private field further away never poisons the nearest public one.
        clear = [email, el(2, 'AXButton', '다음', 10, 60), self.code(3, 10, 200)]
        self.assertEqual(find('아래 거', clear), ('다음', 'located'))
        # A step from a focused private field to a public button stays allowed (P10).
        start = [self.code(1, 10, 10, focused=True), el(2, 'AXButton', '인증번호 받기', 220, 10)]
        self.assertEqual(find('옆에 거', start), ('인증번호 받기', 'located'))

    def test_pointer_and_focus_ties_with_a_private_field_refuse(self):
        under = [self.code(1, 10, 10), el(2, 'AXButton', '확인', 10, 10, w=200)]
        for final in (True, False):
            candidate, reason = resolve(with_pointer(under, 50, 20), classify('이거 어디야', final=final))
            self.assertEqual((candidate, reason), (None, 'private_field'))
        public = [el(1, 'AXButton', '확인', 10, 10, w=200), el(2, 'AXButton', '취소', 10, 10, w=200)]
        self.assertEqual(resolve(with_pointer(public, 50, 20), classify('이거 어디야')), (None, 'ambiguous'))
        both = [self.code(1, 10, 10, focused=True), el(2, 'AXTextField', '이름', 10, 60, w=200, focused=True)]
        self.assertEqual(find('여기 어디야', both), (None, 'private_field'))
        self.assertEqual(find('포커스된 입력란 어디야', both), (None, 'private_field'))

    def test_corrected_step_after_a_located_name_refuses(self):         # P12
        email = el(1, 'AXTextField', '이메일', 10, 10, w=200, identifier='email', binding='e' * 64)
        items = [email, self.code(2, 10, 60), el(3, 'AXButton', '받기', 15, 60, w=60)]
        anchor, reason = resolve(snapshot(items), classify('이메일 어디야'))
        self.assertEqual((anchor.label, reason), ('이메일', 'located'))
        intent = classify('아니, 아래 거')
        self.assertTrue(intent.relative and intent.corrected)
        self.assertEqual(resolve(snapshot(items), intent, anchor=anchor), (None, 'private_field'))

    def test_one_time_and_security_codes_are_private(self):
        for label in ('One-time code', 'One-Time Password', 'one time passcode', 'Security code', '보안코드', '보안 코드',
                      '일회용 비밀번호', '일회용 코드', '인증 코드', 'Verification code', 'OTP'):
            with self.subTest(label=label):
                field = [el(1, 'AXTextField', label, 10, 10, w=200), el(2, 'AXTextField', '이름', 10, 60, w=200)]
                self.assertEqual(find('첫 번째 입력란 어디야', field), (None, 'private_field'))
                if '-' not in label:        # a spoken dash is held by the R2 grammar before any lookup
                    self.assertEqual(find(f'{label} 어디야', field), (None, 'private_field'))
                self.assertEqual(find('두 번째 입력란 어디야', field), ('이름', 'located'))
        for role, label in (('AXButton', 'Send one time code'),('AXButton', '보안코드 재발송'), ('AXLink', 'Forgot PIN'),
                            ('AXButton', '인증번호 받기'), ('AXTextField', 'Promo code'), ('AXTextField', 'Time'),
                            ('AXTextField', '코드명'), ('AXTextField', 'Zip code')):
            with self.subTest(role=role, label=label):
                self.assertEqual(find(f'{label} 어디야', [el(1, role, label, 10, 10, w=200)]), (label, 'located'))


class RankTests(unittest.TestCase):
    """"2번 버튼", "버튼 2번", "button number 2": a badge's number said with its kind."""

    def fields(self, text, final=True):
        r = classify(text, final=final)
        return r.kind, r.role, r.ordinal, r.position, r.role_label, r.query, r.row, r.amount

    def test_explicit_ranks_are_kind_ordinals(self):
        for text, role, n in (('2번 버튼 찾아줘', 'button', 2), ('버튼 2번 어디야?', 'button', 2), ('2번 버튼 어디 있어?', 'button', 2),
                              ('버튼 2번 찾아 줘', 'button', 2), ('2번 링크 보여줘', 'link', 2), ('링크 12번 어디야', 'link', 12),
                              ('1번 단추 어디야', 'button', 1), ('2번 팝업 버튼 어디야', 'popup', 2),
                              ('팝업 버튼 1번 찾아줘', 'popup', 1), ('드롭다운 1번 보여 줘', 'popup', 1),
                              ('라디오 버튼 3번 어디야', 'radio', 3), ('3번 라디오 버튼 찾아줘', 'radio', 3),
                              ('2번 입력란 어디야', 'text', 2), ('입력창 2번 찾아줘', 'text', 2), ('텍스트 필드 1번 어디야', 'text', 1),
                              ('체크박스 2번 보여 줘', 'checkbox', 2), ('2번 체크박스가 어디야', 'checkbox', 2),
                              ('검색창 1번 어디야', 'search', 1), ('하이퍼링크 2번 어디야', 'link', 2),
                              ('find button number 2', 'button', 2), ('where is button number 2?', 'button', 2),
                              ('show me link number 2', 'link', 2), ('Find the radio button number 3 please', 'radio', 3),
                              ('where is popup button number 1', 'popup', 1), ('find text field number 2', 'text', 2),
                              ('highlight checkbox number 12', 'checkbox', 12), ("where's search field number 1", 'search', 1),
                              ('ＦＩＮＤ ＢＵＴＴＯＮ ＮＵＭＢＥＲ ２', 'button', 2)):
            with self.subTest(text=text):
                self.assertEqual(self.fields(text), ('locate', role, n, '', '', '', None, None))
                self.assertFalse(classify(text).effectful)
                partial = classify(text, final=False)
                self.assertEqual((partial.kind, partial.reason, partial.role, partial.ordinal), ('hold', 'partial', role, n))
                self.assertFalse(partial.effectful)

    def test_every_badge_number(self):
        for n in range(1, 13):
            for text in (f'{n}번 버튼 찾아줘', f'버튼 {n}번 어디야', f'find button number {n}'):
                with self.subTest(text=text):
                    self.assertEqual(self.fields(text)[:3], ('locate', 'button', n))

    def test_everything_else_reads_as_before(self):
        literal = {'버튼 2 어디야': '버튼 2', '2 버튼 어디야': '2', '주소 2번 어디야': '주소 2번', '2번 저장 버튼 찾아줘': '2번 저장',
                   '2번 금액 칸 어디야': '2번 금액 칸'}
        for text, query in literal.items():
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.query, r.role, r.ordinal), ('locate', query, '', None))
        rows = {'2번 줄 어디야': ('locate', 2), '2번 줄 금액 어디야': ('locate', 2), '2번 줄 제출해줘': ('submit', 2)}
        for text, (kind, row) in rows.items():
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.role, r.ordinal), (kind, row, '', None))
        for text in ('2번 어디야', '2번 찾아줘', 'where is number 2'):
            with self.subTest(text=text):
                self.assertEqual((classify(text).kind, classify(text).reason), ('hold', 'number_without_role'))
        held = ('2번 버튼 눌러줘', '버튼 2번 눌러줘', '2번 버튼 클릭해줘', '2번 버튼 찾지 마', '2번 버튼 찾고 눌러줘',
                '2번 버튼 찾아줘 그리고 제출해', '아니 2번 버튼 찾아줘', '2번 버튼 5000원으로 바꿔줘', '2번 버튼에 5000원 넣어줘',
                '"2번 버튼" 찾아줘', "find 'button number 2'", '0번 버튼 찾아줘', '02번 버튼 찾아줘', '13번 버튼 찾아줘',
                '2.5번 버튼 찾아줘', '두 번 버튼 찾아줘', '2번 버튼들 찾아줘', '버튼 2번 3번 어디야',
                'click button number 2', 'press button number 2', "don't find button number 2", 'find button 2',
                'find button number two', 'find button number 0', 'find button number 13', 'find buttons number 2',
                'find button number 2 and click it', 'find button no 2', 'find number 2 button', 'show me the 2 button')
        for text in held:
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertFalse(r.effectful)
                    self.assertIsNone(r.amount)
                    self.assertEqual((r.ordinal, r.role), (None, ''), r)
        self.assertEqual(classify('두 번 버튼 찾아줘').query, '두 번')      # "두 번" may be "twice": no digit, no rank
        # A rank no badge shows is held, not read as a label "13번".
        for text in ('0번 버튼 찾아줘', '02번 버튼 찾아줘', '13번 버튼 찾아줘', '버튼 99번 어디야', 'find button number 13'):
            with self.subTest(text=text):
                self.assertEqual((classify(text).kind, classify(text).reason, classify(text).query),
                                 ('hold', 'unsupported', ''))

    def test_ranks_resolve_like_ordinals(self):
        for text, label in (('2번 버튼 찾아줘', '앞으로'), ('버튼 4번 어디야', '도움말'), ('find button number 3', '공유'),
                            ('라디오 버튼 3번 어디야', '현금'), ('3번 라디오 버튼 찾아줘', '현금'), ('팝업 버튼 1번 찾아줘', '국가'),
                            ('2번 입력란 어디야', '이름'), ('find text field number 3', '메모'), ('체크박스 2번 보여 줘', '광고 수신'),
                            ('show me link number 2', '도움말'), ('검색창 1번 어디야', '사이트 검색')):
            with self.subTest(text=text):
                self.assertEqual(find(text, page()), (label, 'located'))
        self.assertEqual(find('버튼 5번 어디야', page()), (None, 'not_found'))
        self.assertEqual(find('2번 버튼 찾아줘', page(), complete=False), (None, 'incomplete_snapshot'))

    def test_a_label_that_looks_like_a_rank_is_not_guessed(self):
        # With "번" the number is the rank; the button literally named "2번" is not picked for it.
        items = [el(1, 'AXButton', '확인', 10, 10), el(2, 'AXButton', '취소', 100, 10), el(3, 'AXButton', '2번', 10, 60)]
        self.assertEqual(find('2번 버튼 찾아줘', items), ('취소', 'located'))
        self.assertEqual(find('버튼 2 어디야', [el(1, 'AXButton', '버튼 2', 10, 10)]), ('버튼 2', 'located'))

    def test_ranks_never_point_at_private_fields(self):
        form = [el(1, 'AXTextField', '아이디', 10, 10, w=200), el(2, 'AXTextField', '비밀번호', 10, 60, w=200),
                el(3, 'AXTextField', '이름', 10, 110, w=200)]
        for text in ('2번 입력란 어디야', '입력창 2번 찾아줘', 'find text field number 2'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    self.assertEqual(find(text, form, final=final), (None, 'private_field'))
        # A rank past the private field is exactly the spoken ordinal, as before.
        self.assertEqual(find('3번 입력란 어디야', form), find('세 번째 입력란 어디야', form))
        secure = [el(1, 'AXSecureTextField', '로그인', 10, 10, w=200), el(2, 'AXTextField', '이름', 10, 60, w=200)]
        self.assertEqual(find('1번 입력란 어디야', secure), (None, 'private_field'))


class _Driver:
    def __init__(self, items, *, complete=True):
        self.items, self.complete, self.acts, self.observes = items, complete, 0, 0

    def observe(self, target, **kwargs):
        self.observes += 1
        live = snapshot(json.loads(json.dumps(self.items)), complete=self.complete)
        return {'type': 'observation', 'obs_id': 'o1', 'live': live}

    def act(self, *args, **kwargs):
        self.acts += 1
        return {'type': 'acted'}

    def scope_window(self, target, window_id):
        return {'type': 'window_scope', 'window_id': window_id}

    def release_targets(self):
        return {'type': 'targets_released', 'observation_invalidated': True}


class _Channel:
    epoch = EPOCH

    def __init__(self, *messages):
        self.messages, self.sent = list(messages), []

    def receive(self, deadline, clock=None):
        return self.messages.pop(0) if self.messages else None

    def pending(self):
        return bool(self.messages)

    def send(self, state, reason, **fields):
        self.sent.append(lr.make_reply(EPOCH, state, reason, **fields))
        return True


class SessionTests(unittest.TestCase):
    def run_session(self, items, *texts, complete=True):
        messages = [{'epoch': EPOCH, 'type': 'partial', 'text': text} for text in texts[:-1]]
        messages.append({'epoch': EPOCH, 'type': 'final', 'text': texts[-1]})
        driver, channel = _Driver(items, complete=complete), _Channel(*messages)
        lr.LiveSession(ARGS, driver, channel).run()
        return driver, channel.sent

    def assert_no_write(self, driver, sent):
        self.assertEqual(driver.acts, 0)
        self.assertFalse(any(reply['state'] == 'confirm' for reply in sent))

    def test_final_locates_the_kind_and_inputs_nothing(self):
        for text, label in (('두 번째 링크 어디야', '도움말'), ('show me the last link', '약관'),
                            ('검색창 어디야', '사이트 검색'), ('맨 오른쪽 버튼 찾아줘', '공유'), ('도움말 링크 찾아줘', '도움말')):
            with self.subTest(text=text):
                driver, sent = self.run_session(page(), text)
                self.assertEqual((sent[-1]['state'], sent[-1]['reason'], sent[-1].get('label')),
                                 ('located', 'target_located', label))
                self.assert_no_write(driver, sent)

    def test_partial_previews_the_kind_and_the_final_resolves_afresh(self):
        # The early ring marks the kind's pick; it is never an anchor, and the final
        # looks again: a link added in between moves the final pick, not the ring.
        for text, early_label, final_label in (('두 번째 링크 어디야', '도움말', '홈'),
                                               ('show me the last link', '약관', '약관'),
                                               ('검색창 어디야', '사이트 검색', '사이트 검색'),
                                               ('도움말 링크 찾아줘', '도움말', '도움말'),
                                               ('맨 오른쪽 버튼 찾아줘', '공유', '공유')):
            with self.subTest(text=text):
                driver, channel = _Driver(page()), _Channel()
                session = lr.LiveSession(ARGS, driver, channel)
                session._preview(text)
                early = channel.sent[-1]
                self.assertEqual((early['state'], early['reason'], early.get('label')),
                                 ('preview', 'target_preview', early_label))
                self.assertNotIn('amount', early)
                self.assertIsNone(session.anchor)
                observes = driver.observes
                driver.items = [el(30, 'AXLink', '새 소식', 10, 30)] + page()
                self.assertTrue(session._final(text))
                self.assertEqual(driver.observes, observes + 1)       # the final looked again
                self.assertEqual((channel.sent[-1]['state'], channel.sent[-1].get('label')), ('located', final_label))
                self.assert_no_write(driver, channel.sent)

    def test_partial_kind_refusals_and_odd_fields_mark_nothing(self):
        for items, text in (([el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 10, 10)], '첫 번째 링크 어디야'),
                            ([el(1, 'AXTextField', '비밀번호', 10, 10, w=200)], '첫 번째 입력란 어디야')):
            with self.subTest(text=text):
                driver, channel = _Driver(items), _Channel()
                session = lr.LiveSession(ARGS, driver, channel)
                session._preview(text)
                self.assertEqual((channel.sent[-1]['reason'], channel.sent[-1].get('label')), ('target_not_found', None))
        driver, channel = _Driver(page(), complete=False), _Channel()
        lr.LiveSession(ARGS, driver, channel)._preview('두 번째 링크 어디야')
        self.assertIsNone(channel.sent[-1].get('label'))

        class Partial:
            kind, query, row, amount, corrected, relative, deictic, spoken, reason = \
                'hold', '', None, None, False, False, False, '', 'partial'
            role, ordinal, position, role_label = 'link', 2, '', ''

        secret = 'private words 비밀'
        for name, value in (('role', 'AXLink'), ('role', secret), ('ordinal', True), ('ordinal', 0),
                            ('position', secret), ('role_label', 5), ('role_label', 'x' * 31),
                            ('relative', True), ('deictic', True), ('row', 2)):
            with self.subTest(name=name, value=value):
                odd = type('Odd', (Partial,), {name: value})()
                self.assertEqual(lr._PreviewIntent.kind_fields(odd, None if name != 'row' else 2), {})
                driver, channel = _Driver(page()), _Channel()
                lr.LiveSession(ARGS, driver, channel, classify=lambda text, **kw: odd)._preview('x')
                self.assertNotEqual(channel.sent[-1].get('label'), '도움말')
                self.assertEqual(driver.acts, 0)
        wanted = lr._PreviewIntent('hold', '', None, False, **lr._PreviewIntent.kind_fields(
            type('Labeled', (Partial,), {'ordinal': None, 'role_label': secret})(), None))
        self.assertNotIn(secret, repr(wanted))
        self.assertIn("role='link'", repr(wanted))
        # A partial that names a control literally still marks it early, as in R2.
        driver, channel = _Driver(page() + [el(18, 'AXButton', '검색창', 400, 600)]), _Channel()
        session = lr.LiveSession(ARGS, driver, channel)
        session._preview('검색창 어디야')
        self.assertEqual((channel.sent[-1]['reason'], channel.sent[-1].get('label')), ('target_preview', '검색창'))
        self.assertEqual(driver.acts, 0)

    def test_refusals_are_held_with_a_menu_reason(self):
        for items, text, complete, reason in (
                ([el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 10, 10)], '첫 번째 링크 어디야', True,
                 'target_ambiguous'),
                (page(), '첫 번째 링크 어디야', False, 'snapshot_incomplete'),
                ([el(1, 'AXTextField', '비밀번호', 10, 10, w=200)], '첫 번째 입력란 어디야', True, 'target_not_found'),
                (page(), '아홉 번째 링크 어디야', True, 'target_not_found')):
            with self.subTest(text=text, reason=reason):
                driver, sent = self.run_session(items, text, complete=complete)
                self.assertEqual((sent[-1]['state'], sent[-1]['reason']), ('held', reason))
                self.assert_no_write(driver, sent)

    def test_field_names_locate_and_private_names_hold_without_any_write(self):
        for text, label in (('이메일 입력란 어디야', '이메일'), ('식비 입력란 어디야', '식비 금액'),
                            ('도서비 금액 입력칸 찾아 줘', '도서비 금액'), ('식비 금액 칸 어디야', '식비 금액')):
            with self.subTest(text=text):
                driver, sent = self.run_session(signup(), text, text)
                self.assertEqual((sent[-1]['state'], sent[-1]['reason'], sent[-1].get('label')),
                                 ('located', 'target_located', label))
                self.assert_no_write(driver, sent)
        items = signup() + [amount(7, '식비 금액', 380)]
        driver, sent = self.run_session(items, '식비 입력란 어디야')
        self.assertEqual((sent[-1]['state'], sent[-1]['reason']), ('held', 'target_ambiguous'))
        self.assert_no_write(driver, sent)
        for text in ('인증번호 어디야', '인증번호 입력란 어디야'):
            with self.subTest(text=text):
                driver, sent = self.run_session([el(1, 'AXTextField', '인증번호', 10, 10, w=200)], text, text)
                self.assertTrue(all(reply.get('label') is None for reply in sent), sent)
                self.assertEqual((sent[-1]['state'], sent[-1]['reason']), ('held', 'target_not_found'))
                self.assert_no_write(driver, sent)

    def test_private_ties_hold_closed_with_nothing_drawn_or_written(self):
        code = [el(1, 'AXTextField', '인증번호', 10, 10, w=200), el(2, 'AXTextField', '인증번호', 10, 60, w=200),
                el(3, 'AXLink', '인증번호', 10, 110)]
        email = el(4, 'AXTextField', '이메일', 300, 10, w=200, focused=True)
        below = [email, el(5, 'AXTextField', '보안코드', 300, 60, w=200), el(6, 'AXButton', '받기', 305, 60, w=60)]
        for items, texts in ((code[:2], ('인증번호 어디야', '인증번호 입력창 어디야')), (code, ('인증번호 어디야',)),
                             (below, ('아래 거',))):
            for text in texts:
                with self.subTest(text=text, items=len(items)):
                    driver, sent = self.run_session(items, text, text)
                    self.assertEqual((sent[-1]['state'], sent[-1]['reason']), ('held', 'target_not_found'))
                    for reply in sent:
                        self.assertFalse({'label', 'target_frame', 'reference', 'token'} & set(reply), reply)
                    self.assert_no_write(driver, sent)

    def test_actions_on_a_kind_are_held_without_any_write(self):
        fields = page() + [el(30, 'AXTextField', '식비 금액', 400, 200, w=120, identifier='food', value='18000',
                              binding='b' * 64)]
        # An action on a kind Live has no local verb for goes to the agent's
        # human-confirmed review: one bare review frame, no look, card or input.
        for text in ('두 번째 체크박스 체크해줘', '첫 번째 버튼 눌러줘', '첫 번째 입력란에 5만 원 넣어줘', 'click the second button'):
            with self.subTest(text=text):
                driver, sent = self.run_session(fields, text)
                self.assertEqual(sent, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
                self.assertEqual((driver.observes, driver.acts), (0, 0))
                self.assert_no_write(driver, sent)
        # A negated action and a correction keep their local hold.
        for text in ('첫 번째 버튼 누르지 마', '아니 두 번째 링크 찾아줘'):
            with self.subTest(text=text):
                driver, sent = self.run_session(fields, text, text)
                self.assertEqual(sent[-1]['state'], 'held')
                self.assert_no_write(driver, sent)

    def test_a_kind_result_hands_on_a_reference_for_a_later_relative_locate(self):
        items = [dict(entry, identifier=f'el-{entry["index"]}') for entry in page()]
        driver, sent = self.run_session(items, '두 번째 링크 어디야')
        self.assertTrue(sent[-1].get('reference'))
        reference = sent[-1]['reference']
        channel = _Channel({'epoch': EPOCH, 'type': 'final', 'text': '오른쪽 거', 'reference': reference})
        lr.LiveSession(ARGS, driver, channel).run()
        self.assertEqual((channel.sent[-1]['state'], channel.sent[-1].get('label')), ('located', '소개'))
        self.assertEqual(driver.acts, 0)


if __name__ == '__main__':
    unittest.main()
