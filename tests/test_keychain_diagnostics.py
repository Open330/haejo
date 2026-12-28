"""Keychain failures name an actionable cause instead of one generic error."""
import ctypes
import unittest

from haejo.credential_diagnostics import recovery
from haejo.credential_vault import keychain_error, keychain_state


class KeychainErrorMappingTests(unittest.TestCase):
    def test_interaction_refused_in_screen_session_means_locked(self):
        error = keychain_error(-25308, 'keychain_write_failed', state=lambda: {'gui_session': True})
        self.assertEqual('keychain_locked', error.code)

    def test_interaction_refused_outside_screen_session_names_the_session(self):
        error = keychain_error(-25308, 'keychain_write_failed', state=lambda: {'gui_session': False})
        self.assertEqual('keychain_session_unavailable', error.code)

    def test_cancelled_or_denied_dialog_is_access_denied(self):
        for status in (-128, -25293):
            self.assertEqual('keychain_access_denied', keychain_error(status, 'keychain_write_failed').code)

    def test_missing_item_and_unknown_status_keep_their_codes(self):
        self.assertEqual('keychain_item_unavailable', keychain_error(-25300, 'keychain_delete_failed').code)
        self.assertEqual('keychain_write_failed', keychain_error(-1, 'keychain_write_failed').code)

    def test_every_new_code_has_a_specific_repair_hint(self):
        for code, reason in (('keychain_locked', 'keychain_locked'),
                             ('keychain_session_unavailable', 'keychain_needs_screen_session'),
                             ('keychain_access_denied', 'keychain_access_denied')):
            self.assertEqual(reason, recovery(code)['reason'])


class DoctorKeychainLineTests(unittest.TestCase):
    """doctor --check over ssh: the session's own lock flag is not the desktop's."""
    SSH = {'SSH_CONNECTION': '10.0.0.2 50000 10.0.0.1 22', 'SSH_TTY': '/dev/ttys009'}

    def check(self, state, env):
        from haejo.credential_diagnostics import keychain_check
        return keychain_check(state, environ=env)

    def test_ssh_shell_reports_session_limit_not_locked(self):
        check, line = self.check({'available': False, 'gui_session': False, 'unlocked': False}, self.SSH)
        self.assertEqual('outside_screen_session', check['status'])
        self.assertTrue(check['remote'])
        self.assertFalse(check['available'])
        self.assertIn('SSH', line)
        self.assertIn('알 수 없어요', line)
        self.assertIn('Mac에서 연 터미널', line)
        self.assertNotIn('잠겨 있어요', line)
        self.assertNotIn('unlock-keychain', line)

    def test_real_lock_in_screen_session_is_still_reported_locked(self):
        check, line = self.check({'available': False, 'gui_session': True, 'unlocked': False}, {})
        self.assertEqual('locked', check['status'])
        self.assertIn('잠겨 있어요', line)

    def test_ssh_does_not_hide_a_lock_seen_from_the_screen_session(self):
        # A tmux server started on the desktop keeps graphic access when attached over ssh.
        check, _ = self.check({'available': False, 'gui_session': True, 'unlocked': False}, self.SSH)
        self.assertEqual('locked', check['status'])

    def test_usable_keychain_over_ssh_stays_available(self):
        check, line = self.check({'available': True, 'gui_session': False, 'unlocked': True}, self.SSH)
        self.assertEqual('available', check['status'])
        self.assertTrue(line.startswith('✓'))

    def test_unreadable_state_is_unknown_not_locked(self):
        check, line = self.check(None, self.SSH)
        self.assertEqual('unknown', check['status'])
        self.assertIsNone(check['available'])
        self.assertNotIn('잠겨', line)

    def test_runtime_hint_outside_screen_session_gives_no_unlock_command(self):
        hint = recovery('keychain_session_unavailable')['hint']
        self.assertNotIn('unlock-keychain', hint)
        self.assertIn('Mac에서 연 터미널', hint)

    def test_doctor_over_ssh_keeps_exit_status_and_never_reads_items(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from haejo import onboard
        checks = [onboard.Check('accessibility', True, 'Accessibility', '', '')]
        helper = {'built': True, 'trusted': True, 'channel': 'launcher', 'name': 'Haejo Helper'}
        workspace = SimpleNamespace(runningApplications=lambda: [SimpleNamespace(activationPolicy=lambda: 0)])
        appkit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
        lines = []
        state = {'available': False, 'gui_session': False, 'unlocked': False}
        with patch.object(onboard, 'check_all', return_value=checks), \
             patch.object(onboard, 'helper_status', return_value=helper), \
             patch.object(onboard, 'run_helper_onboarding', return_value=True), \
             patch('haejo.session.lock_state', return_value={'locked': False}), \
             patch('haejo.credential_vault.keychain_state', return_value=state), \
             patch('haejo.credential_vault.KeychainVault', side_effect=AssertionError('item read')), \
             patch('sys.platform', 'darwin'), \
             patch.dict('os.environ', self.SSH), \
             patch.dict('sys.modules', {'AppKit': appkit}):
            report = onboard.status()
            ok = onboard.run(interactive=False, narrate=lines.append)
        self.assertTrue(report['ok'])
        self.assertTrue(ok)
        self.assertEqual('outside_screen_session', report['checks']['keychain']['status'])
        text = '\n'.join(lines)
        self.assertNotIn('unlock-keychain', text)
        self.assertNotIn('키체인이 잠긴', text)


class _FakeSecurity:
    """SessionGetInfo / SecKeychain* stand-ins; writes through ctypes byref."""
    def __init__(self, attributes, flags):
        self.attributes, self.flags = attributes, flags
        self.SessionGetInfo = self._session
        self.SecKeychainCopyDefault = self._copy
        self.SecKeychainGetStatus = self._status

    def _session(self, _caller, session, attributes):
        ctypes.cast(attributes, ctypes.POINTER(ctypes.c_uint32))[0] = self.attributes
        return 0

    def _copy(self, keychain):
        ctypes.cast(keychain, ctypes.POINTER(ctypes.c_void_p))[0] = 1
        return 0

    def _status(self, _keychain, flags):
        ctypes.cast(flags, ctypes.POINTER(ctypes.c_uint32))[0] = self.flags
        return 0


@unittest.skipUnless(__import__('sys').platform == 'darwin', 'macOS Security session flags')
class KeychainStateTests(unittest.TestCase):
    def test_shell_without_graphic_access_is_not_a_screen_session(self):
        state = keychain_state(release=lambda _ref: None, api=_FakeSecurity(0x5020, 0))
        self.assertEqual({'available': False, 'gui_session': False, 'unlocked': False}, state)

    def test_unlocked_keychain_outside_screen_session_is_usable(self):
        state = keychain_state(release=lambda _ref: None, api=_FakeSecurity(0x5020, 0x7))
        self.assertEqual({'available': True, 'gui_session': False, 'unlocked': True}, state)

    def test_screen_session_with_locked_default_keychain(self):
        state = keychain_state(release=lambda _ref: None, api=_FakeSecurity(0x6030, 0))
        self.assertTrue(state['gui_session'])
        self.assertFalse(state['available'])


if __name__ == '__main__':
    unittest.main()
