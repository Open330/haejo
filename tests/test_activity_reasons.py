"""A failure the terminal can explain is not a bare code in the activity window."""
import re
import unittest
from pathlib import Path

from haejo.failure_guidance import _WORDS

ROOT = Path(__file__).resolve().parents[1]


class ActivityReasonTests(unittest.TestCase):
    def reasons(self):
        source = (ROOT / 'setup/ActivityCenter.swift').read_text(encoding='utf-8')
        table = source.split('private func activityErrorMessage(', 1)[1].split('][code] ??', 1)[0]
        return re.findall(r'"([a-z][a-z0-9_]*)":"([^"]+)"', table)

    def test_every_code_the_terminal_explains_has_words_in_the_window(self):
        self.assertEqual([], sorted(set(_WORDS) - {code for code, _ in self.reasons()}))

    def test_every_first_task_code_has_words_in_the_window(self):
        source = (ROOT / 'haejo/first_run.py').read_text(encoding='utf-8')
        codes = set(re.findall(r"result\('failed', '\w+', error='(\w+)'", source))
        self.assertIn('new_text_area_not_unique', codes)
        self.assertEqual([], sorted(codes - {code for code, _ in self.reasons()}))

    def test_every_flow_library_code_has_words_on_the_flow_page(self):
        source = (ROOT / 'setup/ActivityCenter.swift').read_text(encoding='utf-8')
        table = source.split('private func flowErrorMessage(', 1)[1].split('][code]', 1)[0]
        listed = re.findall(r'"([a-z][a-z0-9_]*)":"', table)
        raised = set(re.findall(r"LibraryError\('(\w+)'", (ROOT / 'haejo/flow_library.py').read_text(encoding='utf-8')))
        self.assertIn('flow_changed', raised)
        self.assertEqual([], sorted(raised - set(listed)))
        self.assertEqual(len(listed), len(set(listed)))

    def test_a_code_without_words_still_says_the_task_did_not_finish(self):
        source = (ROOT / 'setup/ActivityCenter.swift').read_text(encoding='utf-8')
        self.assertIn('][code] ?? ("작업을 마치지 못했어요. 오류 코드: "', source)

    def test_no_code_is_listed_twice(self):
        # Swift traps on a repeated key the first time the table is read.
        codes = [code for code, _ in self.reasons()]
        self.assertEqual(len(codes), len(set(codes)))


if __name__ == '__main__':
    unittest.main()
