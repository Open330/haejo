"""A command typed without --helper says so, instead of printing a traceback."""
import contextlib
import io
import json
import sys
import unittest
from unittest import mock

from haejo import cli
from haejo._driver_factory import DirectPermissionMissing


@unittest.skipUnless(sys.platform == "darwin", "the in-process macOS driver")
class DirectPermission(unittest.TestCase):
    def run_cli(self, *arguments, was_trusted=False):
        from haejo import driver
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(driver, "AXIsProcessTrusted", return_value=False), \
                mock.patch.object(driver.Driver, "_was_trusted", was_trusted), \
                mock.patch("haejo.access_log.AccessLog") as log, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(arguments))
        return code, out.getvalue(), err.getvalue(), log.return_value

    def test_a_person_is_told_to_add_helper(self):
        code, out, err, log = self.run_cli("observe", "com.apple.TextEdit")
        self.assertEqual(1, code)
        self.assertIn("--helper를 붙여", err)
        self.assertNotIn("Traceback", out + err)
        log.task_result.assert_called_once_with(
            {"status": "failed", "error": "accessibility_permission_missing", "stage": "permission"})
        log.finish.assert_called_once_with(1)

    def test_json_names_the_reason_and_that_nothing_started(self):
        code, out, _, _ = self.run_cli("observe", "com.apple.TextEdit", "--json")
        result = json.loads(out)
        self.assertEqual((1, "accessibility_permission_missing", "not_started"),
                         (code, result["error"], result["effect"]))

    def test_losing_the_grant_midway_does_not_claim_nothing_happened(self):
        _, out, _, _ = self.run_cli("observe", "com.apple.TextEdit", "--json", was_trusted=True)
        self.assertEqual("unknown", json.loads(out)["effect"])

    def test_compile_does_not_call_it_a_compile_failure(self):
        _, out, err, _ = self.run_cli("compile", "메모 쓰기")
        self.assertIn("--helper를 붙여", err)
        self.assertNotIn("compile_failed", out)

    def test_listing_running_apps_needs_no_permission(self):
        from haejo import driver
        app = mock.Mock(**{"activationPolicy.return_value": 0, "bundleIdentifier.return_value": "com.example.notes",
                           "localizedName.return_value": "Example", "processIdentifier.return_value": 7})
        with mock.patch.object(driver, "NSWorkspace") as workspace:
            running = workspace.sharedWorkspace.return_value.runningApplications
            running.return_value = [app]
            code, out, err, _ = self.run_cli("apps")
            self.assertEqual((0, ""), (code, err))
            self.assertIn("com.example.notes", out)
            running.return_value = []   # no screen session: say that, not the permission
            code, out, _, _ = self.run_cli("apps")
        self.assertEqual(1, code)
        self.assertIn("세션에 연결돼 있지", out)

    def test_it_is_still_a_runtime_error_for_existing_callers(self):
        self.assertIsInstance(DirectPermissionMissing(), RuntimeError)


if __name__ == "__main__":
    unittest.main()
