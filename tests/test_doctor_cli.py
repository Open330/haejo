"""Exercise read-only doctor output and validate arguments before OS checks."""

try:
    from tests import _isolation  # noqa: F401
except ImportError:
    import _isolation  # noqa: F401

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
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


class AppListTests(unittest.TestCase):
    """macOS 27.3 allows apps one by one; the helper's own grant says nothing about them."""
    APPS = [("Haejo", "open330.haejo.app"), ("메모", "com.apple.Notes"), ("계산기", "com.apple.calculator")]

    def ask(self, answer):
        asked = []
        def allowed(bundle):
            asked.append(bundle)
            return answer(bundle)
        with patch.object(onboard, "_open_apps", return_value=self.APPS):
            return onboard._apps_not_allowed(SimpleNamespace(app_control_allowed=allowed)), asked

    def test_only_apps_macos_refuses_are_listed_and_never_haejo_itself(self):
        waiting, asked = self.ask(lambda bundle: bundle == "com.apple.Notes")
        self.assertEqual([{"name": "계산기", "bundle": "com.apple.calculator"}], waiting)
        self.assertEqual(3, len(asked))
        self.assertEqual([], self.ask(lambda _: True)[0])

    def test_older_macos_asks_once_and_a_failed_question_changes_nothing(self):
        self.assertEqual((None, ["open330.haejo.app"]), self.ask(lambda _: None))
        def broken(_):
            raise OSError("gone")
        self.assertIsNone(self.ask(broken)[0])

    def report(self, **extra):
        checks = [onboard.Check("accessibility", True, "Accessibility", "", "")]
        workspace = SimpleNamespace(runningApplications=lambda: [SimpleNamespace(activationPolicy=lambda: 0)])
        appkit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
        helper = {"built": True, "trusted": True, "channel": "launcher", "name": "Haejo Helper", "bundled": True, **extra}
        lines = []
        with patch.object(onboard, "check_all", return_value=checks), \
             patch.object(onboard, "helper_status", return_value=helper), \
             patch("haejo.session.lock_state", return_value={"locked": False}), \
             patch("haejo.credential_vault.keychain_state", return_value={"available": True}), \
             patch.dict("sys.modules", {"AppKit": appkit}):
            return onboard._run_checks(False, lines.append), "\n".join(lines)

    def test_doctor_names_them_and_stays_ready(self):
        waiting = [{"name": f"앱{n}", "bundle": f"x.y{n}"} for n in range(7)]
        report, text = self.report(apps_not_allowed=waiting)
        self.assertTrue(report["ok"])
        self.assertEqual(waiting, report["checks"]["helper"]["apps_not_allowed"])
        self.assertIn("아직 허용되지 않은 앱: 앱0, 앱1, 앱2, 앱3, 앱4 외 2개.", text)
        self.assertIn("Haejo Helper 옆의 ⓘ", text); self.assertIn("Ask First", text)
        self.assertIn("준비 끝", text)

    def test_nothing_is_said_when_every_app_is_allowed_or_macos_has_no_answer(self):
        for extra, known in (({}, False), ({"apps_not_allowed": []}, True)):
            with self.subTest(extra=extra):
                report, text = self.report(**extra)
                self.assertEqual(known, "apps_not_allowed" in report["checks"]["helper"])
                self.assertNotIn("하나씩 허용", text)


class DoctorSnapshotTests(unittest.TestCase):
    def test_gui_probe_failure_cannot_report_ready(self):
        checks = [onboard.Check("accessibility", True, "Accessibility", "", "")]
        helper = {"built": True, "trusted": True, "channel": "launcher", "name": "Haejo Helper"}
        workspace = SimpleNamespace(runningApplications=lambda: None)
        appkit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
        lines = []
        with patch.object(onboard, "check_all", return_value=checks), \
             patch.object(onboard, "helper_status", return_value=helper), \
             patch("haejo.session.lock_state", return_value={"locked": False}), \
             patch("haejo.credential_vault.keychain_state", return_value={"available": True}), \
             patch.dict("sys.modules", {"AppKit": appkit}):
            report = onboard.status()
            text_ok = onboard.run(interactive=False, narrate=lines.append)
        self.assertFalse(report["ok"])
        self.assertFalse(text_ok)
        self.assertEqual({"locked": False, "attached": None}, report["checks"]["gui_session"])
        self.assertFalse(report["backends"]["direct"]["ready"])
        self.assertEqual({"ready": False, "reason": "desktop_unavailable"},
                         report["backends"]["signed_helper"])
        self.assertIn("화면(GUI) 세션을 확인하지 못했어요", "\n".join(lines))
        self.assertNotIn("준비 끝", "\n".join(lines))

    def test_native_snapshot_keeps_optional_capabilities_separate(self):
        checks = [onboard.Check("accessibility", False, "Accessibility", "", ""),
                  onboard.Check("screen_recording", False, "Screen Recording", "", "")]
        helper = {"built": True, "trusted": True, "screen_capture": False, "channel": "launcher",
                  "name": "Haejo Helper", "screen_name": "Haejo"}
        workspace = SimpleNamespace(runningApplications=lambda: [SimpleNamespace(activationPolicy=lambda: 0)])
        appkit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
        with patch.object(onboard, "check_all", return_value=checks), \
             patch.object(onboard, "helper_status", return_value=helper), \
             patch("haejo.session.lock_state", side_effect=[
                 {"locked": False}, {"locked": True}, {"locked": None}]), \
             patch.dict("sys.modules", {"AppKit": appkit}), \
             patch.object(cli.sys, "platform", "darwin"), \
             patch("haejo.credential_vault.keychain_state",
                   return_value={"available": False, "gui_session": True}), \
             patch.object(onboard, "open_settings") as open_settings, \
             patch.object(onboard, "request_accessibility") as prompt:
            available = onboard.status()
            locked = onboard.status()
            unknown = onboard.status()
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
        self.assertFalse(available["backends"]["direct"]["ready"])
        self.assertTrue(available["backends"]["signed_helper"]["ready"])
        self.assertEqual({"ready": False, "reason": "desktop_unavailable"},
                         locked["backends"]["signed_helper"])
        self.assertFalse(unknown["ok"])
        self.assertEqual({"locked": None, "attached": True}, unknown["checks"]["gui_session"])
        self.assertFalse(unknown["backends"]["direct"]["ready"])
        self.assertEqual({"ready": False, "reason": "desktop_unavailable"},
                         unknown["backends"]["signed_helper"])
        open_settings.assert_not_called()
        prompt.assert_not_called()

    def test_wheel_ready_for_direct_python_still_needs_the_app_for_helper(self):
        checks = [onboard.Check("accessibility", True, "Accessibility", "", "")]
        workspace = SimpleNamespace(runningApplications=lambda: [SimpleNamespace(activationPolicy=lambda: 0)])
        appkit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
        lines = []
        with TemporaryDirectory() as folder, \
             patch.object(onboard, "__file__", str(Path(folder) / "site-packages/haejo/onboard.py")), \
             patch.object(onboard, "check_all", return_value=checks), \
             patch.object(onboard, "helper_status", return_value={"built": False}), \
             patch("haejo.session.lock_state", return_value={"locked": False}), \
             patch.dict("sys.modules", {"AppKit": appkit}), \
             patch.object(onboard, "open_settings") as open_settings, \
             patch.object(onboard, "request_accessibility") as prompt:
            report = onboard.status()
            self.assertTrue(onboard.run(interactive=False, narrate=lines.append))
        self.assertTrue(report["ok"])
        self.assertEqual({"ready": True, "accessibility": True}, report["backends"]["direct"])
        self.assertEqual({"ready": False, "reason": "app_install_required",
                          "install_url": "https://github.com/Open330/haejo/releases",
                          "command": "~/.local/bin/haejo doctor --check --json"},
                         report["backends"]["signed_helper"])
        narration = "\n".join(lines)
        self.assertIn("Python 직접 실행 준비 끝", narration)
        self.assertIn("공증 DMG", narration)
        self.assertNotIn("./build.sh", narration)
        open_settings.assert_not_called()
        prompt.assert_not_called()

    def test_checkout_without_helper_gets_checkout_build_guidance(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "helper").mkdir()
            (root / "build.sh").touch()
            (root / "helper/build.sh").touch()
            with patch.object(onboard, "__file__", str(root / "haejo/onboard.py")):
                self.assertEqual({"reason": "helper_not_built", "command": "./build.sh"},
                                 onboard._helper_installation_guidance())

    def test_direct_client_with_a_helper_binary_gets_launcher_guidance(self):
        checks = [onboard.Check("accessibility", True, "Accessibility", "", "")]
        workspace = SimpleNamespace(runningApplications=lambda: [SimpleNamespace(activationPolicy=lambda: 0)])
        appkit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
        helper = {"built": True, "trusted": False, "channel": "direct"}
        lines = []
        with patch.object(onboard, "check_all", return_value=checks), \
             patch.object(onboard, "helper_status", return_value=helper), \
             patch("haejo.session.lock_state", return_value={"locked": False}), \
             patch.dict("sys.modules", {"AppKit": appkit}), \
             patch.object(onboard, "open_settings") as open_settings:
            report = onboard.status()
            self.assertFalse(onboard.run(interactive=True, narrate=lines.append))
        self.assertFalse(report["ok"])
        self.assertTrue(report["backends"]["direct"]["ready"])
        self.assertEqual("signed_launcher_required", report["backends"]["signed_helper"]["reason"])
        self.assertIn("서명된 런처", "\n".join(lines))
        open_settings.assert_not_called()
