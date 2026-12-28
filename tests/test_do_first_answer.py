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
from haejo.general import GeneralResult, run as run_general
from haejo.helper import InheritedHelperDriver
from haejo.judge import model_decider
from haejo.provider_observation import capture_provider_calls, provider_failure_reason
from haejo.provider_result import UNAVAILABLE_REASONS, ModelNotInstalled, ProviderUnavailable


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
                mock.patch.object(authoring.shutil, "which", return_value="/x"), \
                self.assertLogs("haejo.authoring", "WARNING"), self.assertRaises(RuntimeError) as caught:
            authoring._ask_model("q", timeout=20)
        self.assertNotIsInstance(caught.exception, ModelNotInstalled)

    def refused(self, reason):
        """Claude is installed and refuses; nothing else is installed."""
        def answer(name, *_):
            if name == "claude":
                raise ProviderUnavailable(reason)
            return None
        for patcher in (mock.patch.object(authoring, "_try_cli", side_effect=answer),
                        mock.patch.object(authoring.shutil, "which",
                                          side_effect=lambda name: "/x" if name == "claude" else None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_only_installed_ai_needing_a_login_is_the_reason(self):
        self.refused("not_logged_in")
        with self.assertNoLogs("haejo.authoring", "WARNING"):
            result = authoring.ask_model_result("q", timeout=20)
        self.assertEqual("not_logged_in", result.error.code)
        self.assertIn("로그인이 필요", provider_failure_reason([result.to_dict()]))

    def test_the_reason_is_said_in_words(self):
        for reason in UNAVAILABLE_REASONS:
            for text in (f"런처가 모델 답을 받지 못했습니다 ({reason})",
                         f"시도: claude/cli-json: {reason}; codex/cli-json: FileNotFoundError"):
                said = []
                with mock.patch("haejo.ask.reach_model", side_effect=RuntimeError(text)):
                    self.assertIsNone(ask(Q("kind", "q", lambda raw: raw), narrate=said.append))
                self.assertIn(f"요. ({reason}))", said[-1])
                self.assertNotIn("FileNotFoundError", said[-1])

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

    def test_a_login_reason_survives_the_launcher(self):
        self.refused("not_logged_in")
        reply = {"type": "error", "error": "no_answer",
                 "provider_result_v1": authoring.ask_model_result("q", timeout=20).to_dict()}
        helper = object.__new__(InheritedHelperDriver)
        with mock.patch("haejo.helper.InheritedHelperDriver", return_value=helper) as made, \
                mock.patch.object(helper, "_ask_launcher_response", return_value=reply):
            made.available = lambda: True
            for collecting in (False, True):
                said = []
                with capture_provider_calls() if collecting else contextlib.nullcontext():
                    self.assertIsNone(ask(Q("kind", "q", lambda raw: raw), narrate=said.append))
                self.assertIn("AI에 로그인되어 있지 않아요", said[-1])
                self.assertNotIn("no_answer", said[-1])

    def test_writing_and_compile_say_the_reason_too(self):
        self.refused("not_logged_in")
        said = []
        self.assertIsNone(model_decider(narrate=said.append).compose("인사말", {}))
        self.assertIn("(글을 받지 못했습니다: AI에 로그인되어 있지 않아요", said[-1])
        out = io.StringIO()
        with mock.patch.object(cli, "_make_driver"), \
                mock.patch.object(authoring, "author", side_effect=ProviderUnavailable("not_logged_in")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(1, cli.main(["compile", "메모에 인사말 적기"]))
        self.assertIn("compile_failed: AI에 로그인되어 있지 않아요", out.getvalue())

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

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_two_named_apps_are_not_replaced_by_the_one_in_front(self):
        safari, notes, slack = ("com.apple.Safari", "Safari"), ("com.apple.Notes", "Notes"), ("com.example.chat", "Chat")
        for front in (slack, TERMINAL):
            for said, names in (("사파리에서 본 주소를 메모에 적어줘", ("사파리", "메모")),
                                ("copy the title in Safari to Notes", ("safari", "notes")),
                                ("메일에서 받은 주소를 메모에 붙여줘", ("메일", "메모"))):
                with self.subTest(front=front, said=said):
                    turn, general = self.turn(said, front[0], safari, notes, slack, TERMINAL)
                    self.assertEqual(("unknown_task", "several_apps_named"), (turn.status, turn.error))
                    self.assertIn("({}, {})".format(*names), turn.say.lower())
                    general.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_a_named_app_in_front_is_still_used(self):
        # "메일" here is a web page, and Safari is where the person already is.
        safari = ("com.apple.Safari", "Safari")
        _, general = self.turn("사파리에서 네이버 메일에 들어가줘", safari[0], safari, ("com.apple.mail", "Mail"))
        self.assertEqual(safari[0], general.call_args.args[0])

    def test_an_unnamed_app_is_asked_for_when_only_the_terminal_is_in_front(self):
        turn, general = self.turn("이 버튼 눌러줘", TERMINAL[0], TERMINAL)
        self.assertEqual("unknown_task", turn.status)
        self.assertIn("앱 이름", turn.say)
        general.assert_not_called()

    def test_naming_the_terminal_or_having_another_app_in_front_still_works(self):
        for intent, front, target in (("Terminal 창 읽어줘", TERMINAL[0], TERMINAL[0]),
                                      ("터미널에 나온 오류 메시지 읽어줘", TERMINAL[0], TERMINAL[0]),
                                      ("아이텀 창 읽어줘", "com.googlecode.iterm2", "com.googlecode.iterm2"),
                                      ("터미널 읽어줘", TERMINAL[0], TERMINAL[0]),
                                      ("read the errors in Terminal", TERMINAL[0], TERMINAL[0]),
                                      ("이 버튼 눌러줘", "com.apple.Safari", "com.apple.Safari")):
            with self.subTest(intent=intent):
                _, general = self.turn(intent, front, TERMINAL)
                self.assertEqual(target, general.call_args.args[0])

    def test_a_word_about_terminals_never_sends_the_work_to_one(self):
        for intent in ("terminal 명령어 정리해줘", "iTerm 창에 ls 입력해줘", "콘솔 앱에서 오류 검색해줘"):
            with self.subTest(intent=intent):
                turn, general = self.turn(intent, TERMINAL[0], TERMINAL)
                self.assertEqual("unknown_task", turn.status)
                general.assert_not_called()

    def test_someone_who_did_say_terminal_is_told_how_to_mean_it(self):
        turn, general = self.turn("터미널 글자 크기 키워줘", TERMINAL[0], TERMINAL)
        self.assertIn("“터미널에서 …”", turn.say)
        general.assert_not_called()
        _, general = self.turn("터미널에서 글자 크기 키워줘", TERMINAL[0], TERMINAL)
        self.assertEqual(TERMINAL[0], general.call_args.args[0])

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_the_app_the_text_goes_into_wins_over_the_terminal_in_the_text(self):
        notes = ("com.apple.Notes", "Notes")
        for intent in ("메모에 터미널 명령어 정리라고 적어줘", "메모에 terminal 명령어 정리라고 적어줘",
                       "터미널 말고 메모에 안녕이라고 써줘", "terminal 말고 메모에 안녕이라고 써줘"):
            for name in ("Terminal", "터미널"):
                front = (TERMINAL[0], name)
                with self.subTest(intent=intent, name=name):
                    turn, general = self.turn(intent, front[0], front)
                    self.assertEqual("needs_handoff", turn.status)
                    self.assertIn("haejo launch com.apple.Notes", turn.say)
                    general.assert_not_called()
                    _, general = self.turn(intent, front[0], front, notes)
                    self.assertEqual(notes[0], general.call_args.args[0])

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_text_taken_from_the_terminal_to_a_closed_app_asks_to_open_it(self):
        turn, general = self.turn("터미널에 나온 오류를 메모에 적어줘", TERMINAL[0], TERMINAL)
        self.assertEqual("needs_handoff", turn.status)
        general.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_an_english_name_works_where_the_mac_shows_a_korean_one(self):
        safari, notes = ("com.apple.Safari", "Safari"), ("com.apple.Notes", "메모")
        for intent, target in (("Notes에 안녕이라고 써줘", notes[0]), ("write hello in Notes", notes[0]),
                               ("release notes 읽어줘", safari[0])):
            with self.subTest(intent=intent):
                _, general = self.turn(intent, safari[0], safari, notes)
                self.assertEqual(target, general.call_args.args[0])

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_web_mail_is_not_the_mail_app(self):
        safari, mail = ("com.apple.Safari", "Safari"), ("com.apple.mail", "Mail")
        for intent, target in (("Gmail에서 첫 편지 열어줘", safari[0]), ("지메일에서 첫 편지 열어줘", safari[0]),
                               ("Mail에서 첫 편지 열어줘", mail[0]), ("메일에서 첫 편지 열어줘", mail[0])):
            with self.subTest(intent=intent):
                _, general = self.turn(intent, safari[0], safari, mail)
                self.assertEqual(target, general.call_args.args[0])

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_an_app_that_was_ruled_out_is_not_the_target(self):
        safari, notes = ("com.apple.Safari", "Safari"), ("com.apple.Notes", "Notes")
        for intent in ("메모 말고 이 창에 안녕이라고 써줘", "메모 앱 말고 이 창에 안녕이라고 써줘"):
            _, general = self.turn(intent, safari[0], safari, notes)
            self.assertEqual(safari[0], general.call_args.args[0])

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_reminders_written_with_a_space_is_the_app_only_as_a_place(self):
        safari, reminders = ("com.apple.Safari", "Safari"), ("com.apple.reminders", "Reminders")
        for intent, target in (("미리 알림에 우유 사기 추가해줘", reminders[0]),
                               ("이 회의에 미리 알림 추가해줘", safari[0])):
            with self.subTest(intent=intent):
                _, general = self.turn(intent, safari[0], safari, reminders)
                self.assertEqual(target, general.call_args.args[0])

    @unittest.skipIf(sys.platform == "win32", "macOS app names")
    def test_an_alert_in_the_calendar_is_not_the_reminders_app(self):
        _, general = self.turn("캘린더에서 회의에 10분 전 미리 알림 추가해줘", "com.apple.Safari",
                               ("com.apple.iCal", "Calendar"), ("com.apple.reminders", "Reminders"))
        self.assertEqual("com.apple.iCal", general.call_args.args[0])


class ReasonTests(unittest.TestCase):
    def failed(self, effects):
        result = GeneralResult(ok=False, why="화면을 볼 수 없습니다", effects=set(effects))
        agent = Agent(driver=Apps(("com.apple.Safari", "Safari")), store=None, general=lambda *a: result)
        return agent._work_it_out("Safari에서 이 글 읽어줘", {}, ask=lambda _: True)

    def test_a_task_that_never_began_gives_its_reason_once_and_nothing_else(self):
        turn = self.failed(())
        self.assertEqual("failed", turn.status)
        self.assertEqual("화면을 볼 수 없습니다.", turn.say)
        self.assertTrue(turn.detail["unchecked"])

    def test_after_input_the_reason_is_said_once_and_what_was_not_checked_stays(self):
        said = self.failed(("write_ephemeral",)).say
        self.assertEqual(1, said.count("화면을 볼 수 없습니다"))
        self.assertIn("확인하지 못한 것", said)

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
