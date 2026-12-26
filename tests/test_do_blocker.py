"""`do` names what is really in the way, not always the permission."""
import contextlib
import io
import sys
import unittest
from unittest import mock

from haejo import cli, onboard


def report(locked=False, attached=True):
    return {"checks": {"gui_session": {"locked": locked, "attached": attached}}}


@unittest.skipIf(sys.platform == "win32", "Windows has no permission gate")
class DoBlocker(unittest.TestCase):
    def do(self, state):
        out = io.StringIO()
        with mock.patch.object(onboard, "run", return_value=False), \
                mock.patch.object(onboard, "status", return_value=state), \
                mock.patch.object(cli, "_make_driver", side_effect=AssertionError("started work")), \
                mock.patch("haejo.access_log.AccessLog") as log, contextlib.redirect_stdout(out):
            self.assertEqual(1, cli.main(["do", "메모 써줘", "--helper"]))
        return out.getvalue(), log.return_value.task_result.call_args.args[0]["error"]

    def test_each_blocker_has_its_own_sentence_and_code(self):
        for state, code, words in (
                (report(locked=True), "screen_locked", "잠금을 풀고"),
                (report(locked=True, attached=None), "screen_locked", "잠금을 풀고"),
                (report(attached=False), "gui_session_unavailable", "연결돼 있지 않아요"),
                (report(locked=None), "gui_session_unavailable", "확인하지 못했어요"),
                (report(), "helper_unavailable", "haejo doctor")):
            with self.subTest(code=code, state=state):
                said, recorded = self.do(state)
                self.assertEqual(code, recorded)
                self.assertIn(words, said)
                self.assertEqual(code == "helper_unavailable", "권한" in said)

    def test_a_real_locked_report_is_read_as_locked(self):
        with mock.patch("haejo.session.lock_state", return_value={"locked": True}), \
                mock.patch.object(onboard, "helper_status", return_value={"built": True, "trusted": True, "channel": "launcher"}), \
                mock.patch.object(onboard, "check_all", return_value=[]), \
                mock.patch.object(onboard, "run_helper_onboarding", return_value=True):
            state = onboard.status()
        self.assertFalse(state["ok"])
        self.assertEqual("screen_locked", onboard.blocker(state)[0])


if __name__ == "__main__":
    unittest.main()
