"""The Korean names Haejo gives for System Settings items are the ones macOS shows."""
import platform
import plistlib
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# From macOS 27.3's own Korean strings (SecurityPrivacyExtension, 2026-12-28).
NAMES = {
    'Recently Requested': '최근 요청', 'Choose Apps': '앱 선택', 'Choose App…': '앱 선택…',
    'Ask First': '먼저 물어보기', 'Always': '항상', 'Done': '완료', 'Add': '추가',
    'System Audio Recording Only': '시스템 오디오 녹음만',
    'Screen & System Audio Recording': '화면 및 시스템 오디오 녹음',
    'System & App Protection Override': '시스템 및 앱 보호 기능 오버라이드',
    'Override System Protections': '시스템 보호 기능 오버라이드',
}
SOURCES = [*(ROOT / 'setup').glob('*.swift'), ROOT / 'helper/HaejoHelper.swift', *(ROOT / 'haejo').glob('*.py'),
           ROOT / 'docs/permission-onboarding.md', ROOT / 'docs/installation.md']
STRINGS = Path('/System/Library/ExtensionKit/Extensions/SecurityPrivacyExtension.appex'
               '/Contents/Resources/Localizable.loctable')


class SettingsNames(unittest.TestCase):
    def test_a_name_given_in_both_languages_is_the_one_on_screen(self):
        seen = set()
        for path in SOURCES:
            text = path.read_text(encoding='utf-8')
            for english, korean in NAMES.items():
                for found in re.finditer(r'([가-힣][가-힣 …]*?) ?\*{0,2}\(' + re.escape(english) + r'\)', text):
                    seen.add(english)
                    with self.subTest(file=path.name, english=english):
                        self.assertTrue(found[1].endswith(korean), found[0])
        self.assertLessEqual({'Recently Requested', 'Ask First', 'System Audio Recording Only',
                              'Screen & System Audio Recording'}, seen)

    def test_directions_to_the_screen_list_use_its_name(self):
        for path in SOURCES:
            for found in re.finditer(r'개인정보 보호 및 보안 [>›] (화면[^("\n]*)', path.read_text(encoding='utf-8')):
                with self.subTest(file=path.name):
                    self.assertTrue(found[1].startswith(NAMES['Screen & System Audio Recording']), found[0])

    @unittest.skipUnless(sys.platform == 'darwin' and STRINGS.is_file()
                         and tuple(map(int, (platform.mac_ver()[0] or '0').split('.')[:2])) >= (27, 3), 'macOS 27.3')
    def test_this_mac_still_uses_these_names(self):
        table = plistlib.loads(STRINGS.read_bytes())
        for english, korean in NAMES.items():
            keys = [key for key, text in table['en'].items() if text == english]
            with self.subTest(english=english):
                self.assertIn(korean, [table['ko'].get(key) for key in keys])


if __name__ == '__main__':
    unittest.main()
