"""A wrong app name says which bundle ID was meant."""
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from haejo import app_names, helper
from haejo.app_names import InstalledApps, app_hint, meant_app, with_app_hint


class Apps:
    IDS = {'com.apple.notes': 'com.apple.Notes', 'com.apple.safari': 'com.apple.Safari'}
    NAMES = {'notes': 'com.apple.Notes', '메모': 'com.apple.Notes'}

    def by_id(self, target):
        return self.IDS.get(target.lower())

    def by_name(self, name):
        return self.NAMES.get(name.lower())


class AppNameTests(unittest.TestCase):
    def test_names_and_wrong_case_point_at_the_bundle_id(self):
        import unicodedata
        for target in ('Notes', 'notes', 'Notes.app', '메모', unicodedata.normalize('NFD', '메모'), 'com.apple.notes'):
            hint = app_hint(target, Apps())
            self.assertIn('com.apple.Notes 로 다시', hint, target)
            self.assertNotIn('launch', hint, target)

    def test_only_an_installed_app_is_offered_for_launch(self):
        self.assertIn('haejo launch com.apple.Notes --helper', app_hint('com.apple.Notes', Apps()))
        for target in ('com.example.none', 'NoSuchApp'):
            hint = app_hint(target, Apps())
            self.assertNotIn('launch', hint, target)
            self.assertIn('haejo apps', hint, target)

    def test_odd_targets_and_a_failing_lookup_never_raise(self):
        for target in (None, 3, '', ' ', 'x' * 300, '../Notes', '/Applications/Notes.app'):
            self.assertIsNone(meant_app(target, Apps()))

        class Broken:
            def by_id(self, target): raise RuntimeError
            by_name = by_id
        self.assertIsNone(meant_app('com.apple.Notes', Broken()))

    def test_only_a_missing_app_gets_the_hint(self):
        for code in ('target_not_found', 'invalid_bundle_id', 'application_not_installed'):
            self.assertIn('com.apple.Notes', with_app_hint({'error': code}, 'Notes', Apps())['hint'])
        for reply in ({'type': 'windows'}, {'error': 'window_list_unavailable'},
                      {'error': 'target_not_found', 'hint': 'kept'}):
            self.assertEqual(reply, with_app_hint(reply, 'Notes', Apps()))
        with patch.object(app_names.sys, 'platform', 'win32'):
            self.assertEqual({'error': 'target_not_found'}, with_app_hint({'error': 'target_not_found'}, 'notepad.exe'))

    def test_korean_names_are_read_past_a_damaged_app(self):
        with tempfile.TemporaryDirectory() as root:
            def app(name, part, data):
                path = Path(root, name, 'Contents/Resources', part)
                path.parent.mkdir(parents=True)
                path.write_bytes(data)
            app('A.app', 'InfoPlist.loctable', b'<?xml version="1.0" encoding="UTF-16"?><plist/>')
            app('B.app', 'InfoPlist.loctable', plistlib.dumps({'ko': {'CFBundleDisplayName': '메모'}}))
            app('C.app', 'ko.lproj/InfoPlist.strings', plistlib.dumps({'CFBundleName': '달력'}))
            find = lambda name: InstalledApps._korean_name(name, (root + '/none', root))
            self.assertEqual(root + '/B.app', find('메모'))
            self.assertEqual(root + '/C.app', find('달력'))
            self.assertIsNone(find('없는앱'))

    def test_observe_says_a_locked_screen_first(self):
        with patch('haejo.session.lock_state', return_value={'locked': True}):
            self.assertEqual('screen_locked', helper._explain_not_found('Notes')['reason'])
        with patch('haejo.session.lock_state', return_value={'locked': False}), \
                patch.object(app_names, 'InstalledApps', Apps):
            self.assertIn('com.apple.Notes', helper._explain_not_found('Notes')['hint'])


if __name__ == '__main__':
    unittest.main()
