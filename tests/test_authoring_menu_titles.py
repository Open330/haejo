"""The menu paths the authoring prompt teaches: one command per level, named in each language."""
import json
import re
from pathlib import Path
import unittest

from haejo import library
from haejo.authoring import _SYSTEM
from haejo.existing_file_receipt import SAVE_PATH
from tests.test_korean_menus import ENGLISH, SAVED, TEXTEDIT, walk

SAVED_ENGLISH = {'File': {'New': {}, 'Save': {}, 'Save As…': {}}}


def taught_paths():
    """Every "path": [...] example in the prompt, read as the JSON a model would copy."""
    return [json.JSONDecoder().raw_decode(_SYSTEM, found.end())[0]
            for found in re.finditer(r'"path":\s*', _SYSTEM)]


def builtin_paths():
    flows = (library.textedit_save_as(), library.textedit_new_document(), library.textedit_emphasize(),
             library.finder_open_folder(), library.calendar_today(), library.mail_inbox())
    return [SAVE_PATH] + [step.params['path'] for flow in flows for step in flow.steps if step.action == 'menu']


class TaughtMenuTitles(unittest.TestCase):
    def test_every_example_finds_one_command_on_an_english_and_a_korean_mac(self):
        self.assertTrue(taught_paths())
        for path in taught_paths():
            for shown in ((ENGLISH, SAVED_ENGLISH), (TEXTEDIT, SAVED)):
                with self.subTest(path=path, shown=shown):
                    self.assertTrue(any(walk(menu, path) for menu in shown))

    def test_every_example_level_is_one_the_built_in_recipes_use(self):
        known = [level for path in builtin_paths() for level in path]
        for path in taught_paths():
            for level in path:
                with self.subTest(level=level):
                    self.assertIn(level, known)

    def test_the_listed_korean_titles_are_the_ones_the_built_in_recipes_use(self):
        said = ' '.join(_SYSTEM.split())
        listed = re.search(r'Korean titles as macOS shows them: (.+?)\. ', said)
        self.assertIsNotNone(listed)
        known = [level for path in builtin_paths() for level in path] + [['Save…', '저장…']]
        for pair in listed.group(1).split(', '):
            english, korean = re.fullmatch(r'([A-Za-z… ]+) ([가-힣… ]+)', pair).groups()
            with self.subTest(pair=pair):
                self.assertTrue(any(english in level and korean in level for level in known))

    def test_the_prompt_says_alternatives_are_translations_of_one_command(self):
        said = ' '.join(_SYSTEM.split())
        self.assertIn('the SAME command in different languages', said)
        self.assertIn('Never put two different commands in one list', said)
        self.assertNotIn('["Save As…", "Save…"]', said)

    def test_the_skill_pages_do_not_list_two_commands_as_one(self):
        seen = 0
        for page in sorted((Path(__file__).resolve().parents[1] / 'skill').rglob('*.md')):
            text = page.read_text(encoding='utf8')
            for found in re.finditer(r'"path":\s*(?=\[\[?"File")', text):
                path = json.JSONDecoder().raw_decode(text, found.end())[0]
                seen += 1
                for shown in (ENGLISH, SAVED_ENGLISH, TEXTEDIT, SAVED):
                    with self.subTest(page=page.name, path=path, shown=shown):
                        titles = [title for items in shown.values() for title in items]
                        self.assertLessEqual(len([t for t in titles if t in path[-1]]), 1)
        self.assertGreaterEqual(seen, 2)


if __name__ == '__main__':
    unittest.main()
