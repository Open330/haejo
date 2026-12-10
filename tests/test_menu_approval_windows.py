"""Menu approval on Windows: every transport failure fails closed (mocked; runs anywhere)."""
try:
    from tests import _isolation  # noqa: F401
    from tests.test_menu_approval import flow
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
    from test_menu_approval import flow
import json
import sys
import unittest
from unittest import mock

from haejo import approval_pipe, menu_approval
from haejo.agent import Agent


class WindowsTransportTests(unittest.TestCase):
    def call_with(self, effect):
        with mock.patch.object(sys, 'platform', 'win32'), \
                mock.patch.object(approval_pipe, 'call', side_effect=effect) as pipe:
            return menu_approval.call({'op': 'plan'}, 1.0), pipe

    def test_reply_line_is_parsed_and_request_is_one_json_line(self):
        reply, pipe = self.call_with(lambda line, timeout: b'{"status":"allowed","approval_id":"ap_1"}\n')
        self.assertEqual({'status': 'allowed', 'approval_id': 'ap_1'}, reply)
        line, timeout = pipe.call_args.args
        self.assertTrue(line.endswith(b'\n')); self.assertEqual(1, line.count(b'\n'))
        self.assertEqual({'op': 'plan'}, json.loads(line))
        self.assertEqual(6.0, timeout)

    def test_every_transport_failure_is_menu_unavailable(self):
        for error in (FileNotFoundError(2, 'Haejo app is not answering'), PermissionError('another account'),
                      TimeoutError('read timed out'), OSError(109, 'broken'), AttributeError('AF_UNIX'),
                      ValueError('x'), RuntimeError('unexpected')):
            with self.subTest(error=type(error).__name__), self.assertRaises(menu_approval.MenuUnavailable):
                self.call_with(error)

    def test_malformed_replies_are_menu_unavailable(self):
        for data in (b'', b'not json\n', b'[1,2]\n', b'"allowed"\n', b'\xff\xfe\n'):
            with self.subTest(data=data), self.assertRaises(menu_approval.MenuUnavailable):
                self.call_with(lambda line, timeout, d=data: d)

    def test_platform_without_af_unix_fails_closed(self):
        with mock.patch.object(sys, 'platform', 'linux'), mock.patch.object(menu_approval, 'socket') as fake:
            del fake.AF_UNIX
            with self.assertRaises(menu_approval.MenuUnavailable):
                menu_approval.call({'op': 'plan'}, 1.0)
        fake.socket.assert_not_called()

    def test_plan_with_app_absent_does_not_start_the_run(self):
        with mock.patch.object(sys, 'platform', 'win32'), \
                mock.patch.object(approval_pipe, 'call', side_effect=FileNotFoundError(2, 'absent')):
            approvals, blocked, result = menu_approval.plan(flow(), Agent(driver=mock.Mock()))
        self.assertEqual('approval_unavailable', result['type'])
        self.assertEqual('not_started', result['effect'])

    def test_runtime_confirm_answers_no_when_pipe_fails(self):
        confirm = menu_approval.RuntimeConfirm('notepad.exe', wait=1)
        with mock.patch.object(sys, 'platform', 'win32'), \
                mock.patch.object(approval_pipe, 'call', side_effect=TimeoutError('read timed out')):
            self.assertFalse(confirm('보낼까요?'))
        self.assertEqual('approval_unavailable', confirm.last_outcome)

    def test_pipe_transport_refuses_off_windows(self):
        if sys.platform == 'win32':
            self.skipTest('off-Windows refusal only; the live client is checked against the app on the Windows test VM')
        with self.assertRaises(OSError):
            approval_pipe.call(b'{}\n', 1.0, name=r'\\.\pipe\haejo-approval-test')

    def test_pipe_name_is_per_user(self):
        self.assertEqual(r'\\.\pipe\haejo-approval-S-1-5-21-1-2-3-1001', approval_pipe.pipe_name('S-1-5-21-1-2-3-1001'))


if __name__ == '__main__':
    unittest.main()
