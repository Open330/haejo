"""Ordinary spoken requests that carry a time, range, date or currency go to agent review.

The local grammar (live_intent) holds any sentence with joined digits or a foreign
currency sign before it reads its words. The session hands such a final to the agent
only when a number-neutral second look finds no local kind in it; money entry, rows,
ranks, scroll, submit, Flow, negation, corrections and malformed text stay held.
Every case ends on one terminal frame with nothing observed, offered or done.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import tempfile
import unittest

from haejo import live_runtime as lr
from haejo.live_intent import classify as real_classify

EPOCH = 'b' * 32
ARGS = lr.LiveArgs('com.apple.Safari', 4242, 77, EPOCH)
REVIEW = {'epoch': EPOCH, 'state': 'review', 'reason': 'agent_review'}

REVIEW_FINALS = (
    '12/22 오후 3시 미팅 일정 확인해 줘',
    '11:30에 잡힌 회의 내용 요약해 줘',
    '2026-12-21에 쓴 문서 찾아줘',
    '2~3줄로 요약해줘',
    '$100 이상 지출한 목록 정리해 줘',
    '이 문서의 2-4페이지를 요약해 줘',
    '파일 이름을 1-1로 바꿔 줘',
    'Summarize this page in 3-5 bullet points.',
    'Analyze the 2026-12-20 log file',
)

MONEY_FINALS = ('금액을 3~5만원으로 바꿔줘', '식비 1-2만 원', '3~5천원 입력해줘', '금액을 $100으로 변경해 줘')

OTHER_HELD_FINALS = (
    '3~5', '2026-12-21', '$100', '11:30', '12/22?',             # numbers alone
    '2~3줄로 요약하지 마', "Don't summarize pages 3-5",          # negation
    '아니 2~3줄로 요약해 줘',                                     # correction
    '제출하지 마 2~3줄로 요약해 줘', '1~2번 줄 제출해 줘',          # submit guard, submit
    '아래로 2~3번 스크롤해 줘', 'scroll down 2-3 pages',           # scroll
    '1~2번 줄 금액 찾아 줘', '2~3번 버튼 찾아 줘',                 # row, rank
    '식비를 $100으로 바꿔 줘', 'change it to $100',              # currency with a write verb
    '2-3 플로우 실행해 줘',                                        # saved-Flow phrase
    '그만 2~3', '2~3줄로\u200b요약해 줘',                         # stop word, invisible text
)


class StrictDriver:
    """Records any use at all: a review must never observe, scope, act or release."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append(name)
            raise AssertionError(f'driver.{name} used')
        return record


@dataclass(frozen=True)
class Intent:
    kind: str
    reason: str = ''
    query: str = ''
    row: int | None = None
    role: str = ''
    ordinal: int | None = None
    position: str = ''
    relative: bool = False
    deictic: bool = False
    corrected: bool = False
    submit_forbidden: bool = False


class Harness(unittest.TestCase):
    def final(self, text, classify=real_classify):
        """One final through a real session: (outcome, replies, driver calls)."""
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        fds = [in_r, out_r]
        self.addCleanup(lambda: [os.close(fd) for fd in fds if _open(fd)])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        line = json.dumps({'epoch': EPOCH, 'type': 'final', 'text': text}, ensure_ascii=False).encode()
        os.write(in_w, line + b'\n')
        os.close(in_w)
        driver = StrictDriver()
        session = lr.LiveSession(ARGS, driver, lr.LiveChannel(in_r, out_w, EPOCH), classify=classify,
                                 flow_directory=os.path.join(tmp.name, 'absent-flows'))
        outcome = session.run()
        os.close(out_w)
        data = b''
        while chunk := os.read(out_r, 65536):
            data += chunk
        return outcome, [json.loads(x) for x in data.decode().splitlines()], driver.calls


def _open(fd):
    try:
        os.fstat(fd)
        return True
    except OSError:
        return False


class GeneralRequestReviewTests(Harness):
    def test_local_grammar_still_holds_them_before_any_words(self):
        # The classifier is unchanged: each is a number-shape hold, nothing guarded.
        for text in REVIEW_FINALS:
            with self.subTest(text=text):
                intent = real_classify(text, final=True)
                self.assertEqual(intent.kind, 'hold')
                self.assertIn(intent.reason, lr.NUMBER_REVIEW_HOLDS)
                self.assertIs(intent.corrected, False)
                self.assertIs(intent.submit_forbidden, False)

    def test_requests_with_times_ranges_dates_and_currency_go_to_review(self):
        for text in REVIEW_FINALS:
            with self.subTest(text=text):
                outcome, out, calls = self.final(text)
                self.assertEqual(out, [REVIEW])        # exactly three keys: no words, no numbers
                self.assertEqual(outcome, ('review', 'agent_review'))
                self.assertEqual(calls, [])            # no look, card, input or release


class MoneyEntryStaysHeldTests(Harness):
    def test_money_entry_with_an_unclear_number_keeps_its_amount_hold(self):
        for text in MONEY_FINALS:
            with self.subTest(text=text):
                outcome, out, calls = self.final(text)
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'malformed_amount'}])
                self.assertEqual(outcome, ('held', 'malformed_amount'))
                self.assertEqual(calls, [])


class OtherHoldsStayHeldTests(Harness):
    def test_numbers_alone_and_local_or_guarded_sentences_are_never_reviewed(self):
        for text in OTHER_HELD_FINALS:
            with self.subTest(text=text):
                outcome, out, calls = self.final(text)
                self.assertEqual(len(out), 1, out)
                self.assertEqual(out[0]['state'], 'held', out)
                self.assertEqual(set(out[0]), {'epoch', 'state', 'reason'})
                self.assertEqual(outcome, ('held', out[0]['reason']))
                self.assertEqual(calls, [])


class SecondLookIsRoutingOnlyTests(Harness):
    TEXT = '11:30에 잡힌 회의 내용 요약해 줘'

    def looks(self, first, second):
        seen = []

        def classify(text, *, final=True, flows=()):
            seen.append((text, final))
            if len(seen) == 1:
                return first
            if isinstance(second, Exception):
                raise second
            return second
        return classify, seen

    def test_one_final_look_at_number_neutral_words(self):
        classify, seen = self.looks(Intent('hold', 'split_number'), Intent('hold', 'unsupported'))
        outcome, out, calls = self.final(self.TEXT, classify)
        self.assertEqual(out, [REVIEW])
        self.assertEqual(calls, [])
        self.assertEqual(len(seen), 2, seen)
        self.assertEqual(seen[0], (self.TEXT, True))
        again, final = seen[1]
        self.assertIs(final, True)
        self.assertNotIn('11:30', again)
        self.assertNotIn('30', again)

    def test_a_local_or_odd_second_look_keeps_the_hold(self):
        for second in (Intent('set_amount'), Intent('submit'), Intent('scroll'), Intent('survey'),
                       Intent('flow'), Intent('stop'), Intent('undo'),
                       Intent('locate', query='회의', row=2), Intent('locate', query='회의', role='button'),
                       Intent('locate', query='회의', ordinal=1), Intent('locate', query='회의', relative=True),
                       Intent('locate', query='회의', deictic=True), Intent('locate', query='1'),
                       Intent('hold', 'unsupported', corrected=True),
                       Intent('hold', 'unsupported', submit_forbidden=True),
                       Intent('hold', 'unknown_flow'), Intent('hold', 'split_number'), Intent('hold', 'question'),
                       None, RuntimeError('second look failed')):
            with self.subTest(second=repr(second)[:60]):
                classify, seen = self.looks(Intent('hold', 'split_number'), second)
                outcome, out, calls = self.final(self.TEXT, classify)
                self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'malformed_amount'}])
                self.assertEqual(calls, [])

    def test_guarded_or_other_first_holds_are_never_looked_at_again(self):
        for first in (Intent('hold', 'split_number', corrected=True),
                      Intent('hold', 'malformed_amount', submit_forbidden=True),
                      Intent('hold', 'malformed_text'), Intent('hold', 'too_long'), Intent('hold', 'negated'),
                      Intent('hold', 'ambiguous_unit'), Intent('hold', 'unanchored_amount')):
            with self.subTest(first=first):
                classify, seen = self.looks(first, Intent('hold', 'unsupported'))
                outcome, out, calls = self.final(self.TEXT, classify)
                self.assertEqual(len(seen), 1, seen)
                self.assertEqual(out[0]['state'], 'held')
                self.assertEqual(calls, [])

    def test_no_digit_means_no_second_look(self):
        classify, seen = self.looks(Intent('hold', 'malformed_amount'), Intent('hold', 'unsupported'))
        outcome, out, calls = self.final('금액을 오 만원으로', classify)
        self.assertEqual(len(seen), 1, seen)
        self.assertEqual(out, [{'epoch': EPOCH, 'state': 'held', 'reason': 'malformed_amount'}])
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
