"""Menu side of Live window protection (test only).

Builds tests/fixtures/live_cover_ui.swift after the stubs of
live_controller_check.swift with a temporary copy of setup/LiveController.swift
and runs its headless checks: Haejo's ring is cleared before every confirm
token while the avoidance focus stays, a scroll final drops its preview, a
scroll card keeps its area and centre square as focus even when its ring is
refused, and placement falls back to the centre square on short screens.
Nothing is drawn, no window opens, and no app, microphone or screen is touched.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / 'setup/LiveController.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
FIXTURE = ROOT / 'tests/fixtures/live_cover_ui.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
STUB_END = '@MainActor func run()'


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


class LiveCoverSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(CONTROLLER.read_text())
        self.session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]

    def test_clear_comes_right_before_every_confirm(self):
        approve = self.session.split('func confirm(byPointer: Bool) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertEqual(1, self.session.count('environment.channel.confirm('))
        self.assertIn('environment.overlay.clear()\n        environment.channel.confirm(token: current.token)', approve)
        self.assertNotIn('focus', approve)  # the panel keeps clear of the place through .working

    def test_scroll_final_drops_preview(self):
        final = self.session.split('private func sendFinal(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('if text != lastPartial || localScroll != nil { withdrawPreview() }', final)
        self.assertIn('if localScroll != nil { environment.overlay.clear() }', final)
        self.assertLess(final.index('localScroll = LiveScrollGrammar.direction(of: text)'), final.index('withdrawPreview()'))
        self.assertLess(final.index('environment.overlay.clear()'), final.index('environment.channel.final(text)'))

    def test_placement_uses_square_only_as_fallback(self):
        self.assertIn('return away(from: avoid) ?? away(from: essential) ?? bottom', self.source)
        place = self.source.split('private func place(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('essential: essential)', place)
        # Never under a finger: a pressed control keeps the origin.
        self.assertIn('holdControl.isPressed || keyTalking || confirmControl.isPressed', place)

    def test_card_semantics_unchanged(self):
        confirm = self.session.split('case "confirm":', 1)[1].split('case "held":', 1)[0]
        self.assertIn('highlight(reply, final: true, scroll: offered.scroll != nil)', confirm)
        self.assertNotIn('isShowing', confirm)  # a refused ring never refuses or hides a card


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveCoverSessionTests(unittest.TestCase):
    def test_checks(self):
        stubs = STUBS.read_text()
        self.assertIn(STUB_END, stubs)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copy2(CONTROLLER, folder / 'LiveController.swift')
            shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
            (folder / 'main.swift').write_text(stubs.split(STUB_END, 1)[0] + '\n' + FIXTURE.read_text())
            built = subprocess.run([SWIFTC, '-swift-version', '6', 'LiveController.swift', 'RuntimeStatus.swift',
                                    'main.swift', '-o', 'cover'], cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(folder / 'cover')], capture_output=True, text=True, timeout=60,
                                    stdin=subprocess.DEVNULL)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn('live-cover-ui-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
