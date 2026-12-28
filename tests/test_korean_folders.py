"""Finder recipes and Save As on a Korean Mac: the folder goes by the name macOS shows."""
import unittest
from unittest import mock

from haejo import library, mac_folders


def korean(value=True):
    return mock.patch.object(mac_folders, 'korean_mac', return_value=value)


FINDER = (library.finder_open_folder, library.finder_count_items, library.finder_list_items)


class KoreanFolderTests(unittest.TestCase):
    def test_finder_recipes_use_the_korean_name_for_menu_and_check(self):
        with korean():
            for build in FINDER:
                step = build().bind(folder='Downloads').steps[0]
                self.assertEqual([['Go', '이동'], '다운로드'], step.params['path'])
                self.assertTrue(step.postcondition.check('0 Window  Title: "다운로드" [focused]\n'))
                self.assertFalse(step.postcondition.check('0 Window  Title: "문서" [focused]\n'))
                self.assertIn('다운로드', step.intent_text)

    def test_an_english_mac_keeps_the_english_name(self):
        with korean(False):
            for given in ('Downloads', '다운로드'):
                step = library.finder_open_folder().bind(folder=given).steps[0]
                self.assertEqual([['Go', '이동'], 'Downloads'], step.params['path'])

    def test_save_as_pins_the_folder_the_panel_will_show(self):
        with korean():
            flow = library.textedit_save_as().bind(filename='a.rtf', folder='Downloads')
        self.assertEqual('다운로드', flow.steps[2].selector.value)
        self.assertEqual('다운로드', flow.steps[2].postcondition.equals)
        self.assertEqual('다운로드', flow.steps[-1].binding.destination_identity)

    def test_a_folder_of_ones_own_and_other_recipes_are_left_alone(self):
        with korean():
            flow = library.textedit_save_as().bind(filename='Downloads', folder='Reports')
            note = library.textedit_write_note().bind(text='Downloads')
        self.assertEqual('Reports', flow.steps[-1].binding.destination_identity)
        self.assertEqual('Downloads', flow.steps[-1].binding.resource_identity)
        self.assertTrue(any(s.params.get('text') == 'Downloads' or s.params.get('value') == 'Downloads'
                            for s in note.steps))

    def test_the_first_supported_language_decides(self):
        for languages, want in ((['ko-KR', 'en'], True), (['ko'], True), (['en-KR', 'ko-KR'], False),
                                ([], False), (None, False), ('ko', False)):
            self.assertIs(want, mac_folders.is_korean(languages), languages)


if __name__ == '__main__':
    unittest.main()
