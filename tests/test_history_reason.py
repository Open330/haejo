"""A failed `do` or `observe` leaves its reason in the run history.

Seen in the signed app in a macOS 27.3 VM: both said why in the terminal, and
the activity window showed only "실패".
"""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from haejo import cli
from haejo.access_log import AccessLog, current
from haejo.agent import Agent, Turn, turn_error
from haejo.general import GeneralResult
from haejo.provider_observation import _FAILURE_CODES, provider_failure_code, record_provider_result
from haejo.provider_result import UNAVAILABLE_REASONS, ProviderError, ProviderResult

ROOT = Path(__file__).resolve().parents[1]
APP = "com.example.app"


class Screen:
    def __init__(self, reply):
        self.reply = reply

    def observe(self, target, mode, **_):
        return self.reply

    def wait_until(self, target, condition, timeout_ms=0, poll_ms=0):
        return {"type": "timeout", "last_obs": {"tree": '0 Window  Title: "SECRET"'}}


class ObserveTests(unittest.TestCase):
    def rows(self, reply, *args):
        with tempfile.TemporaryDirectory() as folder:
            log = AccessLog("observe", root=Path(folder) / "Logs")
            token = current.set(log)
            try:
                with mock.patch.object(cli, "_make_driver", return_value=Screen(reply)), \
                        contextlib.redirect_stdout(io.StringIO()):
                    code = cli._main(["observe", APP, *args])
            finally:
                current.reset(token)
                log.close()
            text = log.path.read_text(encoding="utf-8")
        self.assertNotIn("SECRET", text)
        return code, [row for row in map(json.loads, text.splitlines()) if row["event"] == "task_result"]

    def test_a_wait_that_ran_out_names_its_reason_and_app_once(self):
        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                code, rows = self.rows({}, "--until-text", "zz", "--timeout", "1", *extra)
                self.assertEqual(1, code)
                self.assertEqual([("until_timeout", APP)], [(r["error"], r["target"]) for r in rows])

    def test_a_refused_read_names_its_reason(self):
        code, rows = self.rows({"type": "error", "error": "application_not_running", "detail": "SECRET"})
        self.assertEqual(1, code)
        self.assertEqual(["application_not_running"], [r["error"] for r in rows])

    def test_a_read_that_worked_records_no_failure(self):
        code, rows = self.rows({"type": "observation", "tree": '0 Window  Title: "SECRET"'})
        self.assertEqual((0, []), (code, rows))


class DoTests(unittest.TestCase):
    def test_the_most_exact_code_wins_and_text_never_becomes_one(self):
        for turn, code in (
                (Turn("done", "ok"), None),
                (Turn("failed", "x", detail={"error": "target_missing"}), "target_missing"),
                (Turn("failed", "x", detail={"error": "Selector SECRET", "stop_reason": "model_timeout"}), "model_timeout"),
                (Turn("needs_confirm", "x", detail={"missing": ["recipient"]}), "request_incomplete"),
                (Turn("needs_handoff", "x"), "gated"),
                (Turn("unverified", "x"), "commit_unverified"),
                (Turn("failed", "x"), "request_failed")):
            with self.subTest(turn=turn):
                self.assertEqual(code, turn_error(turn))

    def test_a_request_without_an_app_says_so(self):
        driver = mock.Mock(list_targets=lambda: {"apps": []})
        agent = Agent(driver=driver, store=None, general=mock.Mock())
        with mock.patch("haejo.agent._frontmost", return_value=""), \
                mock.patch("haejo.authoring.guess_target", return_value=None):
            self.assertEqual("app_not_named", turn_error(agent._work_it_out("이 버튼 눌러줘", {}, ask=None)))

    def test_the_screen_loop_passes_its_stop_reason_on(self):
        stopped = GeneralResult(ok=False, why="멈췄습니다", stop_reason="no_next_step")
        agent = Agent(driver=mock.Mock(), store=None, general=mock.Mock(return_value=stopped))
        with mock.patch("haejo.authoring.guess_target", return_value=APP):
            self.assertEqual("no_next_step", turn_error(agent._work_it_out("이 버튼 눌러줘", {}, ask=None)))

    def test_an_ai_that_cannot_answer_is_named_whether_it_raised_or_returned_nothing(self):
        from haejo import general
        for raised in (True, False):
            for code, wanted in (("not_logged_in", "not_logged_in"), ("usage_limit", "usage_limit"),
                                 ("ClaudeProtocolError_model_refusal", "model_refused"),
                                 ("PRIVATE_CODE", "no_next_step")):
                def ask(*args, code=code):
                    record_provider_result(ProviderResult("m", "codex", "codex", "cli-json", "error", None,
                                                          ProviderError(code, "SECRET"), .1))
                    if raised:
                        raise RuntimeError("SECRET")
                driver = Screen({"type": "observation", "obs_id": "o",
                                 "tree": "0 Window\n  1 TextField  Identifier: name"})
                with self.subTest(code=code, raised=raised):
                    result = general.run(driver, APP, "이 버튼 눌러줘", ask)
                    self.assertEqual((False, wanted), (result.ok, result.stop_reason))
                    self.assertTrue(result.provider_calls, "the screen was never asked about")

    def test_an_answer_after_a_failure_is_not_a_failure(self):
        failed = {"status": "error", "error": {"code": "not_logged_in"}}
        self.assertEqual("not_logged_in", provider_failure_code([failed]))
        self.assertIsNone(provider_failure_code([failed, {"status": "ok"}]))

    def test_a_reason_already_recorded_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            log = AccessLog("do", root=Path(folder) / "Logs")
            token = current.set(log)
            try:
                cli._record_reason("model_not_installed", "command")
                cli._record_reason("request_failed", "request")
            finally:
                current.reset(token)
                log.close()
            self.assertEqual("model_not_installed", log.last_failure["error"])

    def main(self, *args):
        with tempfile.TemporaryDirectory() as folder:
            log = AccessLog(args[0], root=Path(folder) / "Logs")
            token = current.set(log)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    code = cli._main(list(args))
            finally:
                current.reset(token)
                log.close()
        return code, (log.last_failure or {}).get("error")

    @unittest.skipUnless(sys.platform == "darwin", "Mac screen lock and permissions")
    def test_a_locked_screen_is_named(self):
        with mock.patch("haejo.onboard.run", return_value=True), \
                mock.patch("haejo.session.preflight", return_value={"verdict": "session_locked"}):
            self.assertEqual((1, "screen_locked"), self.main("do", "계산해줘"))

    @unittest.skipUnless(sys.platform == "darwin", "Mac screen lock and permissions")
    def test_doctor_names_what_is_missing(self):
        report = {"ok": False, "checks": {"gui_session": {"locked": False, "attached": True}}}
        with mock.patch("haejo.onboard.run", return_value=False), \
                mock.patch("haejo.onboard.status", return_value=report):
            for args in (("doctor", "--check"), ("doctor", "--json")):
                self.assertEqual((1, "helper_unavailable"), self.main(*args), args)

    def test_a_missing_helper_is_named_when_opening_a_page(self):
        from haejo.helper import HelperUnavailable
        with mock.patch.object(cli, "_make_driver", side_effect=HelperUnavailable("SECRET")):
            self.assertEqual((1, "helper_unavailable"), self.main("open-url", "https://example.com/", "--helper"))

    def test_every_reason_has_words_in_the_window(self):
        table = (ROOT / "setup/ActivityCenter.swift").read_text(encoding="utf-8")
        table = table.split("private func activityErrorMessage(", 1)[1].split("][code] ??", 1)[0]
        words = set(re.findall(r'"([a-z][a-z0-9_]*)":"', table))
        agent = (ROOT / "haejo/agent.py").read_text(encoding="utf-8")
        general = (ROOT / "haejo/general.py").read_text(encoding="utf-8")
        ask = (ROOT / "haejo/ask.py").read_text(encoding="utf-8")
        codes = (set(re.findall(r'error="(\w+)"', agent)) | set(re.findall(r'stop_reason = "(\w+)"', general))
                 | set(re.findall(r'"stop_reason": "(\w+)"', ask))
                 | UNAVAILABLE_REASONS | set(_FAILURE_CODES.values())
                 | {"no_next_step", "request_incomplete", "request_not_understood", "request_failed", "gated", "commit_unverified",
                    "needs_foreground", "needs_pointer", "deadline_exceeded", "cancelled"})
        self.assertEqual([], sorted(codes - words))


if __name__ == "__main__":
    unittest.main()
