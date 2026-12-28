"""An unreadable session state is never reported as a locked keychain (mocked state only)."""
import unittest

from haejo.credential_diagnostics import HINTS, keychain_check, recovery
from haejo.credential_vault import keychain_error

INTERACTION_NOT_ALLOWED = -25308


def _raise():
    raise OSError('session state unavailable')


class KeychainSessionUnknownTest(unittest.TestCase):
    def test_failed_state_read_is_not_called_locked(self):
        error = keychain_error(INTERACTION_NOT_ALLOWED, 'keychain_write_failed', state=_raise)
        self.assertEqual('keychain_session_unavailable', error.code)

    def test_missing_or_unknown_gui_flag_is_not_called_locked(self):
        for state in ({}, {'gui_session': None}, {'gui_session': 'yes'}):
            with self.subTest(state=state):
                error = keychain_error(INTERACTION_NOT_ALLOWED, 'keychain_write_failed', state=lambda s=state: s)
                self.assertEqual('keychain_session_unavailable', error.code)

    def test_confirmed_screen_session_still_reports_locked(self):
        error = keychain_error(INTERACTION_NOT_ALLOWED, 'keychain_write_failed', state=lambda: {'gui_session': True})
        self.assertEqual('keychain_locked', error.code)

    def test_session_hint_never_suggests_unlocking_and_agrees_with_doctor(self):
        reason, hint = HINTS['keychain_session_unavailable']
        self.assertEqual('keychain_needs_screen_session', reason)
        self.assertNotIn('잠금을 해제', hint)
        self.assertEqual('keychain_needs_screen_session', recovery('keychain_session_unavailable')['reason'])
        check, line = keychain_check(None, {'SSH_CONNECTION': '1'})
        self.assertEqual('unknown', check['status'])
        self.assertNotIn('잠겨', line)

    def test_other_statuses_keep_their_codes(self):
        self.assertEqual('keychain_access_denied', keychain_error(-25293, 'x', state=_raise).code)
        self.assertEqual('keychain_item_unavailable', keychain_error(-25300, 'x', state=_raise).code)
        self.assertEqual('keychain_write_failed', keychain_error(-1, 'keychain_write_failed', state=_raise).code)


if __name__ == '__main__':
    unittest.main()
