"""What is in a folder, in each way Finder shows it (trees as read from macOS 27.3)."""
import unittest
from unittest import mock

from haejo import library, mac_folders
from haejo.flow import replay

HEAD = ['0 Window  Title: "응용 프로그램", Identifier: "FinderWindow" [focused]',
        '    1 Outline  Description: 사이드바', '      2 Row', '        3 StaticText  Value: 최근 항목']
STATUS = '      90 StaticText  LabelsV1: Value: "{} 사용 가능", Identifier: "statusBarText"'


def icons(names):
    out = ['      10 List  Description: 아이콘 보기, Identifier: IconView, Secondary Actions: ShowMenu']
    for n, name in enumerate(names):
        out += [f'            {11 + 2 * n} Group  Identifier: {name} [disabled]',
                f'              {12 + 2 * n} Image  Title: {name}, Description: {name}, Identifier: {name}']
    return out


def rows(names):
    out = ['      10 Outline  Description: 목록 보기, Identifier: ListView']
    for n, name in enumerate(names):
        out += [f'        {11 + 2 * n} Image  Description: icon', f'        {12 + 2 * n} TextField  Value: {name}']
    return out


class Finder:
    capabilities = frozenset()

    def __init__(self, body, count):
        self.shown = '\n'.join(HEAD + body + [STATUS.format(f'{count}개의 항목, 4GB')])

    def observe(self, *_a, **_k):
        return {'type': 'observation', 'obs_id': 'o', 'tree': self.shown}

    def wait_until(self, _target, met, **_k):
        return self.observe() if met(self.shown) else {'type': 'error', 'error': 'timeout'}

    def act(self, *_a, **_k):
        return {'type': 'acted'}


class FinderListTests(unittest.TestCase):
    def read(self, body, count):
        with mock.patch.object(mac_folders, 'korean_mac', return_value=True):
            result = replay(Finder(body, count), library.finder_list_items().bind(folder='Applications'))
        self.assertTrue(result.ok, result.log)
        return result.log[-1]['captured']

    def test_names_come_from_the_icon_view_too(self):
        got = self.read(icons(['계산기', '나의 찾기', '날씨']), 3)
        self.assertEqual(['계산기', '나의 찾기', '날씨'], got['목록'])
        self.assertIn('3개의 항목', got['요약'])

    def test_a_long_folder_starts_at_the_beginning_and_still_says_how_many(self):
        got = self.read(icons([f'앱 {n}' for n in range(1, 31)]), 30)
        self.assertEqual([f'앱 {n}' for n in range(1, 16)], got['목록'])
        self.assertIn('30개의 항목', got['요약'])

    def test_the_other_views_still_read_the_editable_names(self):
        self.assertEqual(['가.txt', '나.txt'], self.read(rows(['가.txt', '나.txt']), 2)['목록'])

    def test_an_empty_folder_answers_with_its_count_alone(self):
        self.assertEqual({'요약'}, set(self.read(icons([]), 0)))


if __name__ == '__main__':
    unittest.main()
