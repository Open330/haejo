"""A mistyped command says so before the screen, a permission or a model."""
import contextlib
import io
import sys
import unittest
from unittest import mock

from haejo import cli, onboard


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(cli, "_make_driver", side_effect=AssertionError("made a driver")), \
            mock.patch.object(onboard, "run", side_effect=AssertionError("checked permission")), \
            mock.patch("haejo.session.sandboxed", return_value=False), \
            mock.patch("haejo.session.KeepAwake"), mock.patch("haejo.access_log.AccessLog"), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue() + err.getvalue()


class DoOptions(unittest.TestCase):
    def test_an_unknown_option_is_not_part_of_the_request(self):
        for argv in (("메모 써줘", "--helpr"), ("--bogus", "메모 써줘"), ("메모 써줘", "--app=Notes")):
            with self.subTest(argv=argv):
                code, said = run("do", *argv)
                self.assertEqual(2, code)
                self.assertIn(next(a for a in argv if a.startswith("--")).split("=")[0], said)
                self.assertIn("실행하지 않았습니다", said)

    def test_known_options_and_quoted_requests_pass(self):
        for words in (["메모 써줘", "--helper", "--yes", "-y", "--strict", "--no-indicator", "--learn"],
                      ["터미널에 git commit --amend 입력해줘"], ["--amend 라고 입력해줘"],
                      ["메모 써줘", "--trace", "--odd"], ["메모 써줘", "--think", "2"],
                      ["3", "--", "1"]):
            with self.subTest(words=words):
                self.assertIsNone(cli._unknown_do_option(words))


    def test_a_known_option_written_with_equals_says_how(self):
        code, said = run("do", "메모 써줘", "--think=2")
        self.assertEqual(2, code)
        self.assertIn("--think 2", said)
        self.assertNotIn("쓸 수 없는", said)

    def test_menu_approval_options_need_menu_approval(self):
        words = ["메모 써줘", "--json", "--approval", "ap_1"]
        for on, expected in ((True, None), (False, "--json")):
            with self.subTest(on=on), mock.patch("haejo.menu_approval.enabled", return_value=on):
                self.assertEqual(expected, cli._unknown_do_option(words))


@unittest.skipIf(sys.platform == "win32", "macOS commands")
class UsageBeforeDriver(unittest.TestCase):
    def test_missing_arguments_get_the_usage(self):
        for command in ("resize", "hover", "drag", "capture", "vroid-drag", "vroid-focus"):
            with self.subTest(command=command):
                code, said = run(command)
                self.assertEqual(2, code)
                self.assertIn("usage: haejo " + command, said)

    def test_a_failed_connection_keeps_its_own_answer(self):
        from haejo.helper import HelperLeaseRefused
        point = ["--from", "1", "1", "--to", "9", "9"]
        busy = HelperLeaseRefused("helper_busy")
        for argv in (["hover", "a.b", "--helper", "--to", "9", "9"], ["drag", "a.b", "--helper", *point],
                     ["capture", "a.b", "--helper", "--output", "/nonexistent/x.png"],
                     ["resize", "a.b", "--helper", "--width", "9", "--height", "9"]):
            with self.subTest(command=argv[0]), mock.patch.object(cli, "_make_driver", side_effect=busy):
                with self.assertRaises(HelperLeaseRefused):
                    cli._dispatch_command(argv[0], argv[1:])

    def test_a_driver_is_made_once_and_closed_only_if_made(self):
        made = mock.Mock()
        with mock.patch.object(cli, "_make_driver", return_value=made) as make:
            lazy = cli._DriverOnFirstUse(["--helper"])
            lazy.close()
            make.assert_not_called()
            lazy.observe("a")
            lazy.act("b")
            make.assert_called_once_with(["--helper"])
            lazy.close()
        made.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
