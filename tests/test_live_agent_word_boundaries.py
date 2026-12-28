"""Words whose letters only look like a negation, a minus or a currency go to agent review.

The real classifier and runtime, a fake driver, no screen: a natural general request
such as "회의 시간 제안해 줘" ("안해"), "지마켓 ..." ("지마"), "이미지 마스킹해 줘" ("지 마"),
"PR-123 리뷰해 줘" (a dash) or "환율 1달러 얼마야" (a currency word) is handed to the agent
as review, never to a local action; a real prohibition, negation, correction, money
action, submit or spoken artifact keeps its local hold.

Round 7: a clear noun or app setting the classifier holds as a caption artifact
("유튜브 구독 목록 정리해 줘", "알림 설정 열어주세요") and a descriptive "why doesn't it
work" question ("왜 저장이 안 되지?") also go to review, with the classifier's caption
hold itself unchanged; true artifacts ("[음악]", "구독과 좋아요"), subscribe actions,
real negations, combined commands, stops and money never do. Nothing is observed,
offered or acted for any of them and the words are never echoed.
"""
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from haejo import live_runtime as lr                     # noqa: E402
from tests import test_live_runtime as base              # noqa: E402

REVIEW = {'epoch': base.EPOCH, 'state': 'review', 'reason': 'agent_review'}

# Natural general requests that used to be refused for a substring inside a word.
REVIEWED = (
    '회의 시간 제안해 줘',          # 제안해: "안해" inside a noun
    '이메일 제안해줘',
    '이메일 제안해 주세요',
    '지마켓 주문 내역 정리해 줘',    # 지마켓: "지마" at a noun's start
    '이미지 마스킹해 줘',            # 이미지 마스킹: "지" + "마" across two nouns
    'PR-123 리뷰해 줘',              # a Latin identifier's dash, not a minus
    'JIRA-45 요약해 줘',
    '환율 1달러 얼마야',             # a price question about a foreign currency
    '환율 1달러 얼마야?',
)

# Real prohibitions, negations, corrections and money or local actions: held as before.
HELD = (
    ('제출하지 마', 'negated'),
    ('이 액수 입력하지 마', 'negated'),
    ('저장하지 마', 'negated'),
    ('하지 마세요', 'negated'),
    ('누르지 말아 줘', 'negated'),
    ('누르지 말란 말이야', 'negated'),
    ('보내지 마십시오', 'negated'),
    ('저장 안 해', 'negated'),
    ('저장안해 줘', 'negated'),           # "안" glued after a two-syllable verb noun
    ('다안해 줘', 'negated'),             # "안" glued after a one-syllable adverb
    ('잘 안돼', 'negated'),
    ('이미지 저장하지 마', 'negated'),
    ('이미지 마스킹하지 마', 'negated'),   # a look-alike beside a real prohibition
    ('제안해서 제출해 줘', 'negated'),      # a local submit word
    ('금액 제안해 줘', 'negated'),          # an amount field
    ('이미지 마스킹 비용 결제해 줘', 'negated'),  # a money action
    ('제안해 줘 멈춰', 'negated'),          # a stop word
    ('제안해 줘 아니 제출해', 'negated'),   # a correction
    ('1달러 보내 줘', 'malformed_amount'),
    ('10달러로 바꿔 줘', 'malformed_amount'),
    ('환율 1달러', 'malformed_amount'),       # not a price question
    ('1달러 송금 얼마야', 'malformed_amount'),
    ('usd-100 얼마야', 'malformed_amount'),   # a currency code is never an identifier
    ('PR -123 리뷰해 줘', 'malformed_amount'),  # a spaced dash may be a minus
    ('금액 -5000', 'malformed_amount'),
    ('A-5만 원으로 바꿔 줘', 'malformed_amount'),
)


class WordBoundaryReviewTests(base.SessionHarness):
    def setUp(self):
        super().setUp()
        from haejo.live_intent import classify
        from haejo.live_screen import select
        self.real = dict(classify=classify, select=select)

    def final(self, text):
        driver = base.FakeDriver()
        self.pipes.write(base.req('final', text))
        outcome = self.session(driver, **self.real).run()
        out = self.pipes.replies()
        self.assertEqual(len(out), 1, out)
        self.assertEqual(outcome, (out[0]['state'], out[0]['reason']))
        return out[0], driver

    def test_look_alike_general_requests_go_to_agent_review(self):
        for text in REVIEWED:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.final(text)
                self.assertEqual(reply, REVIEW)
                self.assertEqual(driver.calls, [])         # nothing observed, offered or done
                self.assertNotIn(text, json.dumps(reply, ensure_ascii=False))

    def test_real_negations_and_money_stay_held(self):
        for text, reason in HELD:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.final(text)
                self.assertEqual(reply, {'epoch': base.EPOCH, 'state': 'held', 'reason': reason})
                self.assertEqual(driver.calls, [])

    def test_spoken_artifact_word_stays_held_in_the_classifier(self):
        # The classifier keeps its caption hold for a subtitle word ("구독", "알림설정"); only the
        # runtime's second look (below) hands a clear noun phrase to the agent as review.
        from haejo.live_intent import classify
        for text in CAPTION_NOUN_REVIEWED:
            with self.subTest(text=text):
                intent = classify(text, final=True)
                self.assertEqual((intent.kind, intent.reason), ('hold', 'caption_artifact'))


# A clear noun ("구독 목록") or an app setting ("알림 설정") said as an ordinary request: the
# classifier still holds it as a caption artifact, the runtime hands it to the agent as review.
CAPTION_NOUN_REVIEWED = (
    '유튜브 구독 목록 정리해 줘',
    '유튜브 구독 목록을 정리해 줘',
    '알림설정 열어 줘',
    '알림 설정 열어주세요',
)

# A descriptive "why doesn't it work" question: no prohibition, nothing local to run.
WHY_NOT_REVIEWED = (
    '왜 저장이 안 되지?',
    '왜 저장이 안 되는 거야?',
    '이 버튼이 왜 안 돼?',
    '왜 로그인 안 돼요?',
    '왜 실행이 안 되는지 알려줘',
)

# True spoken artifacts and subscribe actions: the caption hold, never review.
CAPTION_HELD = (
    '구독과 좋아요',
    '구독해 줘',
    '구독 알림 설정',
    '[음악]',
    '(참고) 요약해 줘',
    '시청해 주셔서 감사합니다',
)

# Real negations, combined command attempts, stops, money and amounts beside a "why":
# never review, whatever local outcome they keep.
WHY_NOT_HELD = (
    '저장하지 마',
    '저장 안 해',
    '로그인하지 마세요',
    '왜 저장해 줘 안 돼?',
    '왜 제출해 줘 안 돼?',
    '왜 저장이 안 돼 제출해 줘',
    '왜 저장이 안 되지 멈춰',
    '멈춰 왜 저장이 안 돼?',
    '왜 1달러 결제가 안 돼?',
    '왜 5만 원 저장이 안 되지?',
    '왜 금액 입력이 안 돼?',
    '왜 송금이 안 돼?',
)

# Regression: an explicit request for a caption noun ("보여줘"), spaced or joined: review.
CAPTION_NOUN_REQUEST_REVIEWED = (
    '유튜브 구독목록 보여줘',
    '구독 목록 보여줘',
)

# Regression: the bare noun, a destructive or combined command, a secret copy, or a
# "why doesn't stop work" question naming the stop word: held, never review, no action.
CAPTION_NOUN_REGRESSION_HELD = (
    '구독 목록',
    '구독 목록 삭제하고 저장해줘',
    '알림설정 열어줘 그리고 다른 버튼 클릭해 줘',
    '구독 목록을 지우고 비밀 번호 복사해 줘',
    '왜 멈춰가 안 돼?',
)


class OverrefusalReviewTests(base.SessionHarness):
    """End to end through the real classifier and runtime with a fake driver, no screen."""

    def setUp(self):
        super().setUp()
        from haejo.live_intent import classify
        from haejo.live_screen import select
        self.real = dict(classify=classify, select=select)

    def final(self, text):
        driver = base.FakeDriver()
        self.pipes.write(base.req('final', text))
        outcome = self.session(driver, **self.real).run()
        out = self.pipes.replies()
        self.assertEqual(len(out), 1, out)
        self.assertEqual(outcome, (out[0]['state'], out[0]['reason']))
        return out[0], driver

    def assert_quiet(self, text, reply, driver):
        # Nothing observed, scoped, offered, acted or released; the words are never echoed.
        self.assertEqual(driver.calls, [])
        self.assertLessEqual(set(reply), {'epoch', 'state', 'reason'})   # no offer, kind or approval id
        dumped = json.dumps(reply, ensure_ascii=False)
        self.assertNotIn(text, dumped)
        for word in text.replace('?', ' ').split():
            if len(word) > 1:
                self.assertNotIn(word, dumped)

    def test_caption_nouns_and_settings_go_to_agent_review(self):
        for text in CAPTION_NOUN_REVIEWED:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.final(text)
                self.assertEqual(reply, REVIEW)
                self.assert_quiet(text, reply, driver)

    def test_descriptive_why_not_questions_go_to_agent_review(self):
        for text in WHY_NOT_REVIEWED:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.final(text)
                self.assertEqual(reply, REVIEW)
                self.assert_quiet(text, reply, driver)

    def test_true_spoken_artifacts_keep_the_caption_hold(self):
        from haejo.live_intent import classify
        for text in CAPTION_HELD:
            with self.subTest(text=text):
                self.setUp()
                self.assertEqual(classify(text, final=True).kind, 'hold')
                reply, driver = self.final(text)
                self.assertEqual(reply, {'epoch': base.EPOCH, 'state': 'held', 'reason': 'needs_clarification'})
                self.assert_quiet(text, reply, driver)

    def test_a_control_named_with_a_caption_word_is_still_found_locally(self):
        for text in ('구독 버튼 찾아줘', '구독 목록 찾아 줘', '구독 메뉴 찾아줘', '구독 어디야?', '알림 설정 찾아줘'):
            with self.subTest(text=text):
                self.setUp()
                reply, _ = self.final(text)
                self.assertEqual('locate', reply.get('kind'))
                self.assertNotEqual('agent_review', reply['reason'])

    def test_real_negations_combined_commands_stops_and_money_are_never_review(self):
        for text in WHY_NOT_HELD:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.final(text)
                self.assertIn(reply['state'], ('held', 'stopped'))
                self.assertNotEqual(reply['reason'], 'agent_review')
                self.assert_quiet(text, reply, driver)

    def test_regression_explicit_caption_noun_requests_go_to_agent_review(self):
        # The neutral _plain_locate look is accepted only for an explicit caption noun request.
        for text in CAPTION_NOUN_REQUEST_REVIEWED:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.final(text)
                self.assertEqual(reply, REVIEW)
                self.assert_quiet(text, reply, driver)

    def test_regression_bare_destructive_combined_and_stop_word_cases_stay_held(self):
        # A bare noun, a destructive or combined command, a secret copy or a quoted stop word:
        # held, never review, no driver interaction and no action.
        for text in CAPTION_NOUN_REGRESSION_HELD:
            with self.subTest(text=text):
                self.setUp()
                reply, driver = self.final(text)
                self.assertEqual(reply['state'], 'held')
                self.assertNotEqual(reply['reason'], 'agent_review')
                self.assert_quiet(text, reply, driver)

    def test_the_prior_word_boundary_cases_are_unchanged(self):
        # The new looks never turn an earlier held case into review, nor the reverse.
        for text in REVIEWED:
            with self.subTest(text=text):
                self.setUp()
                self.assertEqual(self.final(text)[0], REVIEW)
        for text, reason in HELD:
            with self.subTest(text=text):
                self.setUp()
                self.assertEqual(self.final(text)[0], {'epoch': base.EPOCH, 'state': 'held', 'reason': reason})


class NeutralNegationTests(unittest.TestCase):
    def test_only_noun_shaped_look_alikes_are_neutralised(self):
        changed = {'지마켓 주문': '뷁마켓 주문', '이미지 마스킹해 줘': '이미뷁 마스킹해 줘',
                   '회의 시간 제안해 줘': '회의 시간 제뷁해 줘', '불안해': '불뷁해'}
        for spaced, neutral in changed.items():
            with self.subTest(spaced=spaced):
                self.assertEqual(lr._neutral_negation(spaced), neutral)
        for spaced in ('하지 마', '하지 마세요', '하지마', '지마라', '지마', '누르지 말아 줘', '하지 말고',
                       '누르지 말란 말이야', '하지 마셔요', '하지 말랬지', '저장안해', '다안해', '잘안해', '안해', '안 해', '이미지 마', '이미지 말아 줘'):
            with self.subTest(spaced=spaced):
                self.assertIsNone(lr._neutral_negation(spaced))

    def test_only_an_unguarded_negated_hold_is_looked_at(self):
        calls = []

        def classify(text, *, final=True):
            calls.append(text)
            return base.Intent('hold', reason='unsupported')
        text = '회의 시간 제안해 줘'
        self.assertTrue(lr._negation_review(base.Intent('hold', reason='negated'), text, classify))
        self.assertEqual(calls, ['회의 시간 제뷁해 줘'])
        for intent in (base.Intent('hold', reason='negated', corrected=True),
                       base.Intent('hold', reason='negated', submit_forbidden=True),
                       base.Intent('hold', reason='negated', submit_forbidden=None),
                       base.Intent('hold', reason='negated '), base.Intent('hold', reason='unsupported'),
                       base.Intent('locate', reason='negated'), None):
            with self.subTest(intent=repr(intent)[:60]):
                calls.clear()
                self.assertFalse(lr._negation_review(intent, text, classify))
                self.assertEqual(calls, [])
        # The second look must find a general request: any local kind or other hold stays held.
        for under in (base.Intent('locate', query='x'), base.Intent('submit'), base.Intent('hold', reason='negated'),
                      base.Intent('hold', reason='unsupported', corrected=True), RuntimeError('look failed')):
            with self.subTest(under=repr(under)[:60]):
                def again(text, *, final=True, under=under):
                    if isinstance(under, Exception):
                        raise under
                    return under
                self.assertFalse(lr._negation_review(base.Intent('hold', reason='negated'), text, again))


if __name__ == '__main__':
    unittest.main()
