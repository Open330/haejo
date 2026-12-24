"""live_phrases: scroll/survey patterns load only when an utterance can need them.

live_intent moved its scroll and screen-survey patterns, unchanged, to
haejo/live_phrases.py and imports them behind a word each pattern requires.
These tests hold that split: the module compiles everything at import, the
words are necessary conditions (so answers cannot change), ordinary
directives never load the module, the phrases that need it still get the
same answers, and the idle warm-up loads it right after live_intent.
Children are fresh interpreters with a temporary HOME and bounded timeouts.
"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import haejo.live_intent as li
import haejo.live_phrases as lp
from haejo import live_runtime as lr

ROOT = Path(__file__).resolve().parent.parent
MOVED = ('_SCROLL_RAW', '_SCROLL_WORD', '_SCROLL_DIRECTION', '_EN_NEGATION', '_SCROLL_UNIT', '_SCROLL_UNIT_EN',
         '_SURVEY_RAW', '_NUMBER_ONLY_KO', '_NUMBER_ONLY_EN')
COMMON = ('2번 행 금액을 3000원으로', '제출 버튼 찾아줘', '식비수정 플로우 실행해 줘', '저장 버튼 찾아줘',
          '아니 오른쪽 거', '이 건 제출해 줘', '첫 번째 줄 금액을 5000원으로 바꿔 줘', 'find the save button',
          '금액 어디야', '링크 찾아줘')
NEEDS = ('맨 위로 스크롤해 줘', 'scroll down a little', '아래로 3칸 스크롤해 줘', '위로 스크롤 하지 마',
         '화면에 뭐가 있어', 'number the buttons', '버튼에 번호 붙여 줘', '2번 어디야', 'where is number 3')
# Locates whose words pass a guard ("번" after where/show, "number ") load the module to
# rule out a number without its kind; their answers are unchanged.
WORDED = ('두 번째 버튼 찾아줘', '2번 버튼 찾아줘', 'find button number 2', '3번째 줄 금액 어디야')


def corpus():
    """Every short string literal in the Live tests, plus probes around each guard word."""
    texts = set(COMMON + NEEDS + WORDED) | {
        'autoscroll down', 'scrollbar up', '스크롤', 'scroll', "don't scroll down", '스크롤 위로',
        '3번 위치 찾아줘', 'show no 2', 'find no 2 please', 'show me number 12 please', 'no 2',
        '스크롤 버튼 어디야', '번호판 어디야', 'Scroll Up a little.', '맨 위로 스크롤해 줘?'}
    for path in sorted((ROOT / 'tests').glob('test_live*.py')):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and 0 < len(node.value) <= 300:
                texts.add(node.value)
    return sorted(texts)


def forms(text):
    """(spaced, compact) exactly as _classify_final hands them to _scroll and _survey."""
    spaced, _ = li._normalize(text)
    return spaced, li._compact(spaced)


class ModuleCompilesAtImport(unittest.TestCase):
    def test_every_moved_pattern_is_compiled_here_and_only_here(self):
        for name in MOVED:
            self.assertIsInstance(getattr(lp, name), re.Pattern, name)
            self.assertFalse(hasattr(li, name), f'{name} is defined twice')
        defined = {t.id for n in ast.parse(Path(lp.__file__).read_text(encoding='utf-8')).body
                   if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
        self.assertEqual(set(MOVED), defined)

    def test_live_phrases_imports_nothing_from_haejo(self):
        tree = ast.parse(Path(lp.__file__).read_text(encoding='utf-8'))
        modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        modules |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertEqual({'__future__', 're'}, modules)      # no cycle back into live_intent


class GuardWordsAreNecessary(unittest.TestCase):
    """A guard may skip a pattern only when that pattern could not have matched."""

    def test_scroll_word(self):
        for text in corpus():
            spaced, compact = forms(text)
            if lp._SCROLL_WORD.search(compact) or lp._SCROLL_WORD.search(spaced):
                self.assertTrue('스크롤' in compact or 'scroll' in compact, text)

    def test_number_without_kind(self):
        for text in corpus():
            spaced, compact = forms(text)
            said = li._SPOKEN_WHERE.fullmatch(compact) or li._SPOKEN_SHOW.fullmatch(compact)
            if said and lp._NUMBER_ONLY_KO.fullmatch(said.group('body')):
                self.assertIn('번', said.group('body'), text)
            if lp._NUMBER_ONLY_EN.fullmatch(spaced):
                self.assertTrue('number ' in spaced or 'no ' in spaced, text)

    def test_the_words_are_literal_in_the_patterns(self):
        # Each pattern spells its guard word with no optional or alternative form.
        self.assertRegex(lp._SCROLL_WORD.pattern, r'^스크롤\|\(\?<!\[a-z\]\)scroll$')
        self.assertIn('[0-9]{1,2}번', lp._NUMBER_ONLY_KO.pattern)
        self.assertIn('(?:number|no) [0-9]', lp._NUMBER_ONLY_EN.pattern)


class AnswersStayTheSame(unittest.TestCase):
    def test_phrases_that_need_the_patterns(self):
        cases = {
            '맨 위로 스크롤해 줘': ('scroll', ''), 'scroll down a little': ('scroll', ''),
            '맨 위로 스크롤해 줘?': ('hold', 'question'), '아래로 3칸 스크롤해 줘': ('hold', 'scroll_unit_required'),
            '위로 스크롤 하지 마': ('hold', 'negated'), "don't scroll down": ('hold', 'negated'),
            '화면에 뭐가 있어': ('survey', ''), 'number the buttons': ('survey', ''),
            '2번 어디야': ('hold', 'number_without_role'), 'where is number 3': ('hold', 'number_without_role'),
            'show no 2': ('hold', 'number_without_role'),
        }
        for text, (kind, reason) in cases.items():
            got = li.classify(text)
            self.assertEqual((kind, reason), (got.kind, got.reason or ''), text)

    def test_scroll_word_inside_a_name_is_still_a_locate(self):
        got = li.classify('스크롤 버튼 어디야')
        self.assertEqual('locate', got.kind)


# A fresh interpreter: which of the given utterances load haejo.live_phrases.
LOADS = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import haejo.live_intent as li
out = {}
for text in json.loads(sys.argv[2]):
    for name in [m for m in sys.modules if m == 'haejo.live_phrases']:
        del sys.modules[name]
    li.classify(text, final=True)
    li.classify(text, final=False)
    out[text] = 'haejo.live_phrases' in sys.modules
print(json.dumps(out))
'''
WARM = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from haejo import live_runtime as lr
warm = lr._FlowWarmer()
warm(); warm()
print(json.dumps(sorted(m for m in sys.modules if m in ('haejo.live_intent', 'haejo.live_phrases'))))
'''


def child(script, *args):
    with tempfile.TemporaryDirectory() as home:
        done = subprocess.run([sys.executable, '-I', '-B', '-c', script, str(ROOT), *args], capture_output=True,
                              text=True, timeout=60, cwd=home,
                              env={'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8', 'HOME': home, 'TMPDIR': home})
    if done.returncode:
        raise AssertionError(done.stderr[-800:])
    return json.loads(done.stdout)


class LoadedOnlyWhenNeeded(unittest.TestCase):
    def test_ordinary_directives_never_load_it(self):
        loads = child(LOADS, json.dumps(COMMON, ensure_ascii=False))
        self.assertEqual([], [t for t in COMMON if loads[t]])

    def test_scroll_and_survey_phrases_load_it(self):
        loads = child(LOADS, json.dumps(NEEDS + WORDED, ensure_ascii=False))
        self.assertEqual([], [t for t in NEEDS + WORDED if not loads[t]])
        for text in WORDED:
            self.assertEqual('locate', li.classify(text).kind, text)

    def test_idle_warm_up_loads_it_right_after_the_classifier(self):
        self.assertEqual(('live_intent', 'live_phrases'), lr._FLOW_WARM[:2])
        self.assertEqual(['haejo.live_intent', 'haejo.live_phrases'], child(WARM))


if __name__ == '__main__':
    unittest.main()
