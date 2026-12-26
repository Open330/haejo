"""What a first `do` says on a Mac with no AI, or with only a terminal in front.

Seen on a signed build in a macOS 27.3 VM: four English fallback lines, then
"app_control_not_allowed" about Terminal, for a request that named TextEdit.
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

from haejo import authoring, cli
from haejo.access_log import AccessLoggingDriver
from haejo.agent import Agent
from haejo.ask import Q, ask
from haejo.general import run as run_general
from haejo.helper import InheritedHelperDriver
from haejo.provider_result import ModelNotInstalled


class Apps:
    def __init__(self, *running):
        self.running = running

    def list_targets(self):
        return {"apps": [{"id": i, "displayName": n} for i, n in self.running]}


TERMINAL = ("com.apple.Terminal", "Terminal")
TEXTEDIT = ("com.apple.TextEdit", "TextEdit")


@unittest.skipIf(sys.platform == "win32", "model providers are not started on Windows")
class NoModelTests(unittest.TestCase):
    def setUp(self):
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        for patcher in (mock.patch.dict("os.environ", {"PATH": empty.name}),
                        mock.patch.dict(authoring._unavailable_until, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_absent_commands_are_one_answer_without_fallback_noise(self):
        with self.assertNoLogs("haejo.authoring", "WARNING"), \
                self.assertRaisesRegex(ModelNotInstalled, "claude, codex, opencode, cxweb"):
            authoring._ask_model("q", timeout=20)

    def test_an_installed_command_that_fails_is_still_logged(self):
        with mock.patch.object(authoring, "_try_cli", side_effect=RuntimeError("broken")), \
                self.assertLogs("haejo.authoring", "WARNING"), self.assertRaises(RuntimeError) as caught:
            authoring._ask_model("q", timeout=20)
        self.assertNotIsInstance(caught.exception, ModelNotInstalled)

    def test_the_launcher_reply_keeps_the_reason(self):
        envelope = authoring.ask_model_result("q", timeout=20).to_dict()
        self.assertEqual("ModelNotInstalled", envelope["error"]["code"])
        helper = object.__new__(InheritedHelperDriver)
        reply = {"type": "error", "error": "no_answer", "provider_result_v1": envelope}
        with mock.patch.object(helper, "_ask_launcher_response", return_value=reply):
            self.assertIsNone(helper.ask_launcher("q"))
        self.assertEqual("ModelNotInstalled", helper.last_ask_error)
        with mock.patch.object(InheritedHelperDriver, "available", return_value=True), \
                mock.patch("haejo.helper.InheritedHelperDriver", return_value=helper) as made, \
                mock.patch.object(helper, "_ask_launcher_response", return_value=reply):
            made.available = lambda: True
            with self.assertRaises(ModelNotInstalled):
                authoring.reach_model("q")

    def test_only_a_caller_that_asked_is_stopped(self):
        question = Q("kind", "q", lambda raw: raw)
        self.assertIsNone(ask(question))
        with self.assertRaises(ModelNotInstalled):
            ask(question, raise_not_installed=True)

    @unittest.skipUnless(sys.platform == "darwin", "uses the Mac readiness check")
    def test_do_stops_before_any_app_and_records_why(self):
        out = io.StringIO()
        with mock.patch("haejo.onboard.run", return_value=True), \
                mock.patch("haejo.session.preflight", return_value={"verdict": "ready"}), \
                mock.patch.object(cli, "_make_driver", return_value=Apps(TERMINAL)), \
                mock.patch.object(cli, "_indicator_for", return_value=contextlib.nullcontext()), \
                mock.patch("haejo.access_log.record_failure") as recorded, \
                mock.patch.object(Agent, "_work_it_out", side_effect=AssertionError("looked at an app")), \
                mock.patch("haejo.access_log.AccessLog"), contextlib.redirect_stdout(out):
            trace = os.path.join(os.environ["PATH"], "trace.json")
            self.assertEqual(1, cli.main(["do", "처음 보는 부탁 하나 해줘", "--helper", "--trace", trace]))
            self.assertTrue(os.path.exists(trace))
        self.assertIn("AI 모델을 부를 명령을 찾지 못했습니다", out.getvalue())
        self.assertIn("아직 아무것도 하지 않았어요", out.getvalue())
        self.assertEqual("model_not_installed", recorded.call_args.args[0])


class TargetTests(unittest.TestCase):
    def turn(self, intent, front, *running):
        general = mock.Mock(side_effect=RuntimeError("reached"))
        agent = Agent(driver=Apps(*running), store=None, general=general)
        with mock.patch("haejo.agent._frontmost", return_value=front):
            return agent._work_it_out(intent, {}, ask=lambda _: True), general

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_the_korean_name_with_a_space_is_the_app(self):
        _, general = self.turn("텍스트 편집기에 안녕이라고 써줘", TERMINAL[0], TERMINAL, TEXTEDIT)
        self.assertEqual(TEXTEDIT[0], general.call_args.args[0])

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_a_named_app_that_is_closed_is_not_replaced_by_the_terminal(self):
        turn, general = self.turn("텍스트 편집기에 안녕이라고 써줘", TERMINAL[0], TERMINAL)
        self.assertEqual("needs_handoff", turn.status)
        self.assertIn("haejo launch com.apple.TextEdit --helper", turn.say)
        general.assert_not_called()

    def test_an_unnamed_app_is_asked_for_when_only_the_terminal_is_in_front(self):
        turn, general = self.turn("이 버튼 눌러줘", TERMINAL[0], TERMINAL)
        self.assertEqual("unknown_task", turn.status)
        self.assertIn("앱 이름", turn.say)
        general.assert_not_called()

    def test_naming_the_terminal_or_having_another_app_in_front_still_works(self):
        for intent, front, target in (("Terminal 창 읽어줘", TERMINAL[0], TERMINAL[0]),
                                      ("터미널에 나온 오류 메시지 읽어줘", TERMINAL[0], TERMINAL[0]),
                                      ("아이텀 창 읽어줘", "com.googlecode.iterm2", "com.googlecode.iterm2"),
                                      ("이 버튼 눌러줘", "com.apple.Safari", "com.apple.Safari")):
            with self.subTest(intent=intent):
                _, general = self.turn(intent, front, TERMINAL)
                self.assertEqual(target, general.call_args.args[0])


    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_an_alert_in_the_calendar_is_not_the_reminders_app(self):
        _, general = self.turn("캘린더에서 회의에 10분 전 미리 알림 추가해줘", "com.apple.Safari",
                               ("com.apple.iCal", "Calendar"), ("com.apple.reminders", "Reminders"))
        self.assertEqual("com.apple.iCal", general.call_args.args[0])


class ReasonTests(unittest.TestCase):
    def test_a_screen_that_cannot_be_read_says_which_app_and_what_to_do(self):
        class Refused(Apps):
            def get_app_state(self, *args, **kwargs):
                return {"type": "error", "error": "app_control_not_allowed", "target": "com.apple.Safari"}
            observe = observe_actions = get_app_state
        said = run_general(Refused(), "com.apple.Safari", "읽기", lambda *a: None,
                           approve=lambda _: True, narrate=lambda _: None).why
        self.assertIn("com.apple.Safari", said)
        self.assertIn("app_control_not_allowed", said)
        self.assertIn("앱 목록에 이 앱을 추가", said)

    def test_a_locked_screen_is_not_recorded_as_a_missing_window(self):
        for reason, code in (("screen_locked", "screen_locked"), ("minimized", "no_window_content")):
            log = mock.Mock()
            inner = mock.Mock()
            inner.observe.return_value = {"type": "error", "error": "no_window_content", "reason": reason}
            AccessLoggingDriver(inner, log).observe("com.apple.TextEdit")
            self.assertEqual(code, log.event.call_args.kwargs["error"])


if __name__ == "__main__":
    unittest.main()
