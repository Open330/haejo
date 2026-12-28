"""Haejo Live R3 read-only name forms: English "<label> button", Korean-English toolbar aliases,
"<이름> 칸" for a named text field, and a Korean kind ordinal said without a verb.

Real classifier, real selector (``select`` and ``resolve``) and a real LiveSession over
synthetic AX rows. Every form only ever locates: no card, no act, one fresh read.
"""
import unittest

from haejo import live_runtime as lr
from haejo import live_screen as screen
from haejo.live_intent import classify
from haejo.live_screen import resolve, select

try:
    from tests.test_live_roles import ARGS, EPOCH, _Channel, _Driver, el, find, page, snapshot
except ImportError:
    from test_live_roles import ARGS, EPOCH, _Channel, _Driver, el, find, page, snapshot


def editor():
    """An English toolbar (doc editor shape)."""
    return [el(1, 'AXPopUpButton', 'Font', 20, 44, w=160), el(2, 'AXPopUpButton', 'Size', 190, 44, w=60),
            el(3, 'AXButton', 'Bold', 270, 44, w=28), el(4, 'AXButton', 'Save', 700, 44, w=60),
            el(5, 'AXButton', 'Share', 770, 44, w=60), el(6, 'AXButton', 'Sign in', 840, 90, w=60),
            el(7, 'AXButton', 'Refresh', 840, 44, w=50)]


def signup():
    return [el(1, 'AXTextField', '이름', 100, 120, w=300), el(2, 'AXTextField', '이메일', 100, 170, w=300),
            el(3, 'AXTextField', '인증번호', 100, 220, w=200), el(4, 'AXButton', '인증번호 받기', 320, 220, w=120),
            el(5, 'AXButton', '가입하기', 100, 450, w=120)]


def intent_fields(text, final=True):
    r = classify(text, final=final)
    return r.kind, r.query, r.role, r.ordinal, r.position, r.role_label, r.row, r.amount, r.effectful


class EnglishButtonNameTests(unittest.TestCase):
    def test_named_buttons_are_plain_name_locates(self):
        for text, query in (('find the sign in button', 'sign in'), ('find the bold button', 'bold'),
                            ('where is the save button?', 'save'), ('show me the share button', 'share'),
                            ('Find the Save button please', 'save'), ('highlight the save as pdf button', 'save as pdf'),
                            ("where's the refresh button", 'refresh')):
            with self.subTest(text=text):
                self.assertEqual(intent_fields(text), ('locate', query, '', None, '', '', None, None, False))
                p = classify(text, final=False)
                self.assertEqual((p.kind, p.reason, p.query), ('hold', 'partial', query))

    def test_everything_else_stays_held(self):
        for text in ('find the button', 'find this button', 'find that button', 'show me the 2 button',
                     'find the button 2 button', 'find the next button', 'find the previous button',
                     'find the second save button', 'find the last save button', 'click the save button',
                     'press the bold button', "don't find the save button", 'find the save and close button',
                     'find the save button and click it', 'find the "save" button', "find the 'bold' button",
                     'find the sign in buttons', 'find the click button', 'find the number button',
                     'find the very long name of the button', 'find the save button twice', 'where is Sign in',
                     'find the first button and the save button', 'find my button', 'find the it button'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertNotEqual(r.kind, 'locate')
                    self.assertEqual((r.query, r.role, r.ordinal, r.amount), ('', '', None, None))
                    self.assertFalse(r.effectful)

    def test_selection(self):
        items = editor()
        for text, label in (('find the sign in button', 'Sign in'), ('find the bold button', 'Bold'),
                            ('where is the save button?', 'Save'), ('show me the share button', 'Share')):
            with self.subTest(text=text):
                self.assertEqual(find(text, items), (label, 'located'))
                self.assertEqual(select(snapshot(items), classify(text)).label, label)
        self.assertEqual(find('find the print button', items), (None, 'not_found'))
        two = items + [el(8, 'AXButton', 'Save', 600, 300, w=60)]
        self.assertEqual(find('where is the save button?', two), (None, 'ambiguous'))
        self.assertIsNone(select(snapshot(two), classify('where is the save button?')))
        # A field whose name is a credential is never pointed at by this form either.
        pin = [el(1, 'AXTextField', 'PIN', 10, 10, w=120), el(2, 'AXButton', 'OK', 200, 10)]
        self.assertEqual(find('find the pin button', pin), (None, 'private_field'))
        # A plain name on a partial read is located as in R2, a tie is refused there too.
        self.assertEqual(find('find the bold button', items, complete=False), ('Bold', 'located'))
        self.assertEqual(find('where is the save button?', two, complete=False), (None, 'ambiguous'))


class AliasTests(unittest.TestCase):
    def test_korean_names_of_english_labels(self):
        items = editor()
        for text, label in (('공유 버튼 어디야', 'Share'), ('공유 어디야', 'Share'), ('글꼴 드롭다운 어디야', 'Font'),
                            ('폰트 드롭다운 찾아줘', 'Font'), ('글꼴 어디야', 'Font'), ('글자 크기 어디야', 'Size'),
                            ('글꼴 크기 드롭다운 어디야', 'Size'), ('새로고침 어디야', 'Refresh'), ('새로 고침 버튼 찾아줘', 'Refresh'),
                            ('굵게 버튼 어디야', 'Bold')):
            with self.subTest(text=text):
                self.assertEqual(find(text, items), (label, 'located'))
                self.assertEqual(find(text, items, final=False), (label, 'preview'))

    def test_spacing_variants_and_reload(self):
        for label in ('새로 고침', '새로고침', 'Reload', 'Refresh'):
            for text in ('새로고침 어디야', '새로 고침 어디야'):
                with self.subTest(label=label, text=text):
                    self.assertEqual(find(text, [el(1, 'AXButton', label, 10, 10)]), (label, 'located'))
        self.assertEqual(find('글자 크기 어디야', [el(1, 'AXPopUpButton', 'Font size', 10, 10)]), ('Font size', 'located'))

    def test_two_of_a_set_are_ambiguous_not_ranked(self):
        for items, text in (([el(1, 'AXButton', '새로 고침', 10, 10), el(2, 'AXButton', 'Refresh', 100, 10)], '새로고침 어디야'),
                            ([el(1, 'AXButton', '공유', 10, 10), el(2, 'AXButton', 'Share', 100, 10)], '공유 버튼 어디야'),
                            ([el(1, 'AXPopUpButton', 'Font size', 10, 10), el(2, 'AXPopUpButton', 'Size', 100, 10)],
                             '글자 크기 어디야'),
                            ([el(1, 'AXButton', 'Reload', 10, 10), el(2, 'AXButton', 'Refresh', 100, 10)], '새로 고침 어디야')):
            with self.subTest(text=text):
                self.assertEqual(find(text, items), (None, 'ambiguous'))

    def test_no_general_spacing_or_partial_word_match(self):
        self.assertEqual(find('자동저장 어디야', [el(1, 'AXCheckBox', '자동 저장', 10, 10)]), (None, 'not_found'))
        self.assertEqual(find('크기 어디야', editor()), (None, 'not_found'))
        self.assertEqual(find('공유 어디야', [el(1, 'AXButton', 'Share link', 10, 10)]), (None, 'not_found'))
        self.assertEqual(find('find the share button', [el(1, 'AXButton', '공유', 10, 10)]), (None, 'not_found'))


class FieldNameTests(unittest.TestCase):
    def test_named_text_field_by_kan(self):
        for text, label in (('이메일 칸 어디야', '이메일'), ('이름 칸 찾아줘', '이름'), ('이메일 칸이 어디야', '이메일')):
            with self.subTest(text=text):
                self.assertEqual(find(text, signup()), (label, 'located'))
                self.assertEqual(find(text, signup(), final=False), (label, 'preview'))
                self.assertEqual(select(snapshot(signup()), classify(text)).label, label)
                r = classify(text)
                self.assertEqual((r.kind, r.role, r.row, r.amount), ('locate', '', None, None))

    def test_amount_rules_and_competition_are_kept(self):
        food = el(10, 'AXTextField', '식비 금액', 500, 120, w=120)
        plain = el(11, 'AXTextField', '식비', 500, 170, w=120)
        self.assertEqual(find('식비 칸 어디야', [food]), ('식비 금액', 'located'))
        self.assertEqual(find('식비 칸 어디야', [food, plain]), ('식비 금액', 'located'))   # the alias still wins
        self.assertEqual(find('식비 칸 어디야', [plain]), ('식비', 'located'))
        self.assertEqual(find('식비 칸 어디야', [food, el(12, 'AXTextField', '식비 금액', 500, 220, w=120)]),
                         (None, 'ambiguous'))
        self.assertEqual(find('식비 칸 어디야', [food], complete=False), (None, 'incomplete_snapshot'))
        self.assertEqual(find('금액 칸 어디야', [food, plain]), (None, 'not_found'))
        self.assertEqual(find('식비 금액 칸 어디야', [el(13, 'AXTextField', '식비 금액', 10, 10, w=120)]),
                         ('식비 금액', 'located'))
        # The literal name wins, as in R2.
        literal = signup() + [el(6, 'AXButton', '이메일 칸', 500, 500)]
        self.assertEqual(find('이메일 칸 어디야', literal), ('이메일 칸', 'located'))

    def test_refusals(self):
        self.assertEqual(find('이메일 칸 어디야', signup(), complete=False), (None, 'not_found'))
        two = signup() + [el(6, 'AXTextField', '이메일', 500, 170, w=200)]
        self.assertEqual(find('이메일 칸 어디야', two), (None, 'ambiguous'))
        self.assertEqual(find('인증번호 칸 어디야', signup()), (None, 'private_field'))
        self.assertEqual(find('가입하기 칸 어디야', signup()), (None, 'not_found'))     # a button is not a field
        self.assertEqual(find('여기 칸 어디야', signup()), (None, 'not_found'))
        self.assertEqual(find('이메일 칸 어디야', [el(1, 'AXStaticText', '이메일', 10, 10)]), (None, 'not_found'))

    def test_the_amount_alias_helper_itself_is_unchanged(self):
        snap = screen._parse(snapshot(signup()))
        self.assertEqual(screen._field_alias_matches(snap, '이메일 칸', False), [])
        self.assertIsNone(screen._field_alias_matches(snap, '이메일', False))
        food = screen._parse(snapshot([el(10, 'AXTextField', '식비 금액', 10, 10, w=120)]))
        self.assertEqual([i.label for i in screen._field_alias_matches(food, '식비 칸', False)], ['식비 금액'])


class BareOrdinalTests(unittest.TestCase):
    def test_ordinal_and_kind_alone(self):
        for text, role, n in (('두 번째 링크', 'link', 2), ('세 번째 체크박스', 'checkbox', 3), ('첫 번째 버튼', 'button', 1),
                              ('첫째 버튼', 'button', 1), ('2번째 링크', 'link', 2), ('열두 번째 버튼', 'button', 12),
                              ('두 번째 입력란', 'text', 2), ('셋째 라디오 버튼', 'radio', 3), ('첫 번째 드롭다운', 'popup', 1),
                              ('두번째링크', 'link', 2)):
            with self.subTest(text=text):
                self.assertEqual(intent_fields(text), ('locate', '', role, n, '', '', None, None, False))
                p = classify(text, final=False)
                self.assertEqual((p.kind, p.reason, p.role, p.ordinal), ('hold', 'partial', role, n))

    def test_nothing_else_without_a_verb(self):
        for text in ('2번', '2번 링크', '두 번째', '링크', '두 번째 도움말 링크', '마지막 링크', '맨 오른쪽 버튼', '포커스된 입력란',
                     '두 번째 링크 눌러', '두 번째 링크 클릭', '"두 번째 링크"', '아니 두 번째 링크', '두 번째 링크 말고',
                     '두 번째 링크 아니 세 번째 링크', '두 번째 링크 5000원', '두번째 링크 그리고 제출', '두 번째 링크요',
                     '두 번째 링크 하나', '두 번째 버튼들', '백 번째 링크', '두 번째 링크 누르지 마'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    r = classify(text, final=final)
                    self.assertNotEqual(r.kind, 'locate')
                    self.assertEqual((r.role, r.ordinal, r.amount), ('', None, None))
                    self.assertFalse(r.effectful)
        for text, row in (('두 번째 줄', 2), ('두 번째 줄 금액', 2)):
            with self.subTest(text=text):
                r = classify(text)
                self.assertEqual((r.kind, r.row, r.role), ('locate', row, ''))

    def test_selection(self):
        for text, label in (('두 번째 링크', '도움말'), ('세 번째 라디오 버튼', '현금'), ('첫 번째 버튼', '뒤로'),
                            ('두 번째 체크박스', '광고 수신'), ('두 번째 입력란', '이름')):
            with self.subTest(text=text):
                self.assertEqual(find(text, page()), (label, 'located'))
                self.assertEqual(select(snapshot(page()), classify(text)).label, label)
        self.assertEqual(find('다섯 번째 링크', page()), (None, 'not_found'))
        self.assertEqual(find('두 번째 링크', page(), complete=False), (None, 'incomplete_snapshot'))
        overlap = [el(1, 'AXLink', 'A', 10, 10), el(2, 'AXLink', 'B', 40, 12)]
        self.assertEqual(find('첫 번째 링크', overlap), (None, 'ambiguous'))
        private = [el(1, 'AXTextField', '비밀번호', 10, 10, w=200), el(2, 'AXTextField', '이름', 10, 60, w=200)]
        self.assertEqual(find('첫 번째 입력란', private), (None, 'private_field'))


class SessionTests(unittest.TestCase):
    def run_final(self, items, text):
        driver = _Driver(items)
        channel = _Channel({'epoch': EPOCH, 'type': 'final', 'text': text})
        lr.LiveSession(ARGS, driver, channel).run()
        self.assertEqual(driver.acts, 0)
        self.assertEqual(driver.observes, 1, 'one fresh read')
        self.assertFalse([r for r in channel.sent if r['state'] in ('confirm', 'dispatched', 'verified')])
        return channel.sent[-1]

    def test_every_form_locates_on_a_fresh_read_and_writes_nothing(self):
        for items, text, label in ((editor(), 'find the sign in button', 'Sign in'), (editor(), '공유 버튼 어디야', 'Share'),
                                   (editor(), '글꼴 드롭다운 어디야', 'Font'), (editor(), '새로고침 어디야', 'Refresh'),
                                   (signup(), '이메일 칸 어디야', '이메일'), (page(), '두 번째 링크', '도움말')):
            with self.subTest(text=text):
                reply = self.run_final(items, text)
                self.assertEqual((reply['state'], reply['reason'], reply.get('label')),
                                 ('located', 'target_located', label))

    def test_refusals_and_actions_hold_without_a_label(self):
        # A missing or protected field keeps its local hold: no label, nothing done.
        for items, text in ((signup(), '인증번호 칸 어디야'),):
            with self.subTest(text=text):
                driver, channel = _Driver(items), _Channel({'epoch': EPOCH, 'type': 'final', 'text': text})
                lr.LiveSession(ARGS, driver, channel).run()
                self.assertEqual(channel.sent[-1]['state'], 'held')
                self.assertNotIn('label', channel.sent[-1])
                self.assertFalse([r for r in channel.sent if r['state'] in ('review', 'confirm', 'dispatched', 'verified')])
                self.assertEqual(driver.acts, 0)
        # An action or a quoted name has no local kind: one bare agent-review frame,
        # no look, label, card, input or automatic send.
        for items, text in ((page(), '두 번째 링크 눌러'), (editor(), 'click the save button'),
                            (editor(), 'find the "save" button'), (page(), '"두 번째 링크"')):
            with self.subTest(text=text):
                driver, channel = _Driver(items), _Channel({'epoch': EPOCH, 'type': 'final', 'text': text})
                lr.LiveSession(ARGS, driver, channel).run()
                self.assertEqual(channel.sent, [{'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}])
                self.assertEqual((driver.observes, driver.acts), (0, 0))


if __name__ == '__main__':
    unittest.main()
