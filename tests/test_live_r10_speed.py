"""Haejo Live startup: agent-review regexes compile on first use or in the idle warm-up.

Importing live_runtime compiles none of the 16, an ordinary amount directive
needs none, a review phrase compiles what it uses, and the idle warmer compiles
one per step after the saved-Flow modules. Children are fresh interpreters with
a temporary HOME; the driver is the test FakeDriver.
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from haejo import live_runtime as lr

try:
    from tests.test_live_runtime import EPOCH, SAFARI, FakeDriver
except ImportError:
    from test_live_runtime import EPOCH, SAFARI, FakeDriver

ROOT = Path(__file__).resolve().parent.parent
AMOUNT = '2번 행 금액을 3000원으로'
REVIEWED = ('PR-123 리뷰해 줘', '왜 저장이 안 되지?', '유튜브 구독 목록 정리해 줘')

HEAD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from haejo import live_runtime as lr
def compiled():
    return sum(r._regex is not None for r in lr._REVIEW_REGEXES)
out = {'start': compiled()}
"""
WARM = HEAD + r"""
warm = lr._FlowWarmer(regexes=lr._REVIEW_REGEXES)
for _ in lr._FLOW_WARM:
    warm()
out['modules'] = ['haejo.live_flow' in sys.modules, compiled()]
out['steps'] = []
more = True
while more:
    more = warm()
    out['steps'].append(compiled())
out['done'] = warm.done
print(json.dumps(out))
"""
USE = HEAD + r"""
from haejo.live_intent import classify
def review(text):
    intent = classify(text, final=True)
    return any(look(intent, text, classify)
               for look in (lr._form_review, lr._number_review, lr._negation_review, lr._caption_review))
amount, *reviewed = json.loads(sys.argv[2])
out['amount'] = [review(amount), compiled()]
out['reviewed'] = [review(text) for text in reviewed]
out['used'] = compiled()
print(json.dumps(out))
"""


def child(script, *args):
    with tempfile.TemporaryDirectory() as home:
        done = subprocess.run([sys.executable, '-I', '-B', '-c', script, str(ROOT), *args], capture_output=True,
                              text=True, timeout=60, cwd=home,
                              env={'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8', 'HOME': home, 'TMPDIR': home})
    if done.returncode:
        raise AssertionError(done.stderr[-800:])
    return json.loads(done.stdout)


class ReviewRegexesAreLazy(unittest.TestCase):
    def test_all_sixteen_are_listed_and_valid(self):
        found = set()
        for value in vars(lr).values():
            for item in value if isinstance(value, tuple) else (value,):
                if isinstance(item, lr._LazyRegex):
                    found.add(id(item))
        self.assertEqual(16, len(lr._REVIEW_REGEXES))
        self.assertEqual(found, {id(r) for r in lr._REVIEW_REGEXES})
        for regex in lr._REVIEW_REGEXES:
            self.assertIsInstance(regex.compiled(), re.Pattern)
            self.assertIs(regex.compiled(), regex.compiled())

    def test_flags_and_methods_are_the_regex_own(self):
        regex = lr._LazyRegex('a(b)', re.I)
        self.assertIsNone(regex._regex)
        self.assertEqual('B', regex.search('xAB').group(1))
        self.assertEqual(('x-', 1), regex.subn('-', 'xAB'))
        self.assertIsNone(regex.fullmatch('xAB'))

    def test_import_and_amount_compile_none_and_review_phrases_compile_on_use(self):
        out = child(USE, json.dumps([AMOUNT, *REVIEWED]))
        self.assertEqual(0, out['start'])
        self.assertEqual([False, 0], out['amount'])
        self.assertEqual([True] * len(REVIEWED), out['reviewed'])
        self.assertGreater(out['used'], 0)


class WarmedAfterFlow(unittest.TestCase):
    def test_one_regex_per_step_after_every_module(self):
        out = child(WARM)
        self.assertEqual(0, out['start'])
        self.assertEqual([True, 0], out['modules'])
        self.assertEqual(list(range(1, 17)), out['steps'])
        self.assertTrue(out['done'])

    def test_an_import_failure_leaves_the_regexes_to_first_use(self):
        regex = lr._LazyRegex('a')
        warm = lr._FlowWarmer(('x',), importer=mock.Mock(side_effect=ImportError('x')), regexes=(regex,))
        self.assertFalse(warm())
        self.assertTrue(warm.done)
        self.assertIsNone(regex._regex)
        self.assertTrue(regex.fullmatch('a'))

    def test_run_live_warms_the_modules_then_the_regexes(self):
        with mock.patch.object(lr, 'LiveSession') as made:
            made.return_value.run.return_value = ('stopped', 'input_closed')
            made.return_value.dispatched = False
            code = lr.run_live([SAFARI, '4242', '77'],
                               environ={'HAEJO_LIVE_EPOCH': EPOCH, 'HAEJO_HELPER_FD': '3'},
                               make_driver=lambda argv: FakeDriver(), preflight=lambda: {'verdict': 'ready'},
                               platform='darwin')
        self.assertEqual(0, code)
        self.assertEqual([*lr._FLOW_WARM, *lr._REVIEW_REGEXES], made.call_args.kwargs['warm']._pending)


if __name__ == '__main__':
    unittest.main()
