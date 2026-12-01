"""Exercise read-only doctor output and validate arguments before OS checks."""

try:
    from tests import _isolation  # noqa: F401
except ImportError:
    import _isolation  # noqa: F401

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from haejo import cli, onboard


class DoctorCliTests(unittest.TestCase):
    def invoke(self, *args):
        with redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()) as stderr:
            code = cli.main(["doctor", *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_invalid_flags_or_positional_arguments_never_check_the_os(self):
        with patch("haejo.session.sandboxed") as sandboxed:
            for args in (("--jsno",), ("extra",), ("--check", "--check")):
                with self.subTest(args=args):
                    code, stdout, stderr = self.invoke(*args)
                    self.assertEqual(2, code)
                    self.assertEqual("", stdout)
                    self.assertIn("usage: haejo doctor", stderr)
            code, stdout, stderr = self.invoke("--json", "--unknown")
        self.assertEqual(2, code)
        self.assertEqual("invalid_arguments", json.loads(stdout)["error"])
        self.assertEqual("", stderr)
        sandboxed.assert_not_called()

    def test_json_is_read_only_even_without_check_flag(self):
        report = {"type": "doctor", "ok": True, "checks": {}}
        with patch.object(cli.sys, "platform", "darwin"), \
             patch("haejo.session.sandboxed", return_value=False), \
             patch("haejo.session.KeepAwake") as stay_awake, \
             patch("haejo.legacy_data.migrate_legacy_data") as migrate, \
             patch.object(onboard, "run") as interactive, \
             patch.object(onboard, "status", side_effect=[report, dict(report, ok=False)]):
            for args, expected in ((("--json",), 0), (("--check", "--json"), 1)):
                code, stdout, stderr = self.invoke(*args)
                self.assertEqual(expected, code)
                self.assertEqual(expected == 0, json.loads(stdout)["ok"])
                self.assertEqual("", stderr)
        stay_awake.assert_not_called()
        migrate.assert_not_called()
        interactive.assert_not_called()

    def test_read_only_text_retains_its_status_output(self):
        def check(*, interactive):
            self.assertFalse(interactive)
            print("Mac state")
            return False

        with patch.object(cli.sys, "platform", "darwin"), \
             patch("haejo.session.sandboxed", return_value=False), \
             patch("haejo.session.KeepAwake") as stay_awake, \
             patch("haejo.legacy_data.migrate_legacy_data") as migrate, \
             patch.object(onboard, "run", side_effect=check):
            self.assertEqual((1, "Mac state\n", ""), self.invoke("--check"))
        stay_awake.assert_not_called()
        migrate.assert_not_called()

    def test_json_for_platform_and_sandbox_refusals(self):
        with patch.object(cli.sys, "platform", "win32"):
            code, stdout, stderr = self.invoke("--json")
        self.assertEqual((2, "unsupported_platform", ""), (code, json.loads(stdout)["error"], stderr))
        with patch.object(cli.sys, "platform", "darwin"), \
             patch("haejo.session.sandboxed", return_value=True):
            code, stdout, stderr = self.invoke("--json")
        self.assertEqual((3, "sandboxed", ""), (code, json.loads(stdout)["error"], stderr))


class DoctorSnapshotTests(unittest.TestCase):
    def test_native_snapshot_keeps_optional_capabilities_separate(self):
        checks = [onboard.Check("accessibility", False, "Accessibility", "", ""),
                  onboard.Check("screen_recording", False, "Screen Recording", "", "")]
        helper = {"built": True, "trusted": True, "screen_capture": False, "channel": "launcher",
                  "name": "Haejo Helper", "screen_name": "Haejo"}
        workspace = SimpleNamespace(runningApplications=lambda: [SimpleNamespace(activationPolicy=lambda: 0)])
        appkit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
        with patch.object(onboard, "check_all", return_value=checks), \
             patch.object(onboard, "helper_status", return_value=helper), \
             patch("haejo.session.lock_state", side_effect=[{"locked": False}, {"locked": True}]), \
             patch.dict("sys.modules", {"AppKit": appkit}), \
             patch.object(cli.sys, "platform", "darwin"), \
             patch("haejo.credential_vault.keychain_state",
                   return_value={"available": False, "gui_session": True}), \
             patch.object(onboard, "open_settings") as open_settings, \
             patch.object(onboard, "request_accessibility") as prompt:
            available = onboard.status()
            locked = onboard.status()
        self.assertTrue(available["ok"])
        self.assertFalse(locked["ok"])
        self.assertEqual({"locked": False, "attached": True}, available["checks"]["gui_session"])
        self.assertEqual({"locked": True, "attached": None}, locked["checks"]["gui_session"])
        self.assertTrue(available["checks"]["accessibility"]["ok"])
        self.assertTrue(available["checks"]["accessibility"]["required"])
        self.assertFalse(available["checks"]["screen_recording"]["ok"])
        self.assertFalse(available["checks"]["screen_recording"]["required"])
        self.assertFalse(available["checks"]["keychain"]["available"])
        self.assertEqual("launcher", available["checks"]["helper"]["channel"])
        open_settings.assert_not_called()
        prompt.assert_not_called()
