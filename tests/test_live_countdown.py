"""Haejo Live confirmation card countdown, compiled with the real source.

The Swift fixture reuses the channel, speech and overlay stubs of
live_controller_check.swift and drives LiveSession with a manual clock and
scheduler. Nothing here creates a window, reads the window server or opens the
microphone.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'setup/LiveController.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
FIXTURE = ROOT / 'tests/fixtures/live_countdown.swift'
SWIFTC = shutil.which('swiftc')


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


class LiveCountdownSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_countdown_only_renders(self):
        body = self.source.split('private func scheduleCountdown', 1)[1].split('\n    }\n', 1)[0]
        # One display tick through the injected scheduler, kept with the arm so
        # every ending cancels it; no deadline, approval or send from it.
        self.assertIn('cancelArm = environment.after(', body)
        self.assertIn('current == self.generation', body)
        self.assertIn('self.card?.token == token', body)
        self.assertIn('self.phase == .confirming', body)
        for forbidden in ('cancelCard', 'cancelDeadline', 'confirm(', 'settle', 'shownAt =', 'channel', 'Timer'):
            self.assertNotIn(forbidden, body)
        self.assertNotIn('Timer', self.source)
        self.assertNotIn('repeats: true', self.source)

    def test_lifetime_and_arm_unchanged(self):
        self.assertIn('static let cardLifetime: TimeInterval = 30', self.source)
        self.assertIn('static let cardArmDelay: TimeInterval = 0.6', self.source)
        self.assertIn('var cardRemainingSeconds: Int? {', self.source)

    def test_render_uses_the_count(self):
        render = self.source.split('if let card = session.card {', 1)[1].split('} else {', 1)[0]
        self.assertIn('LiveCard.lockLine(armed: armed, remaining: remaining)', render)
        self.assertIn('LiveCard.lockUrgent(armed: armed, remaining: remaining) ? liveWarning', render)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveCountdownSessionTests(unittest.TestCase):
    def test_countdown_swift6(self):
        stubs = STUBS.read_text().split('\nvar failures = 0', 1)[0]
        self.assertIn('final class LiveChannel', stubs)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copy2(SOURCE, folder / 'LiveController.swift')
            shutil.copy2(ROOT / 'RuntimeStatus.swift', folder / 'RuntimeStatus.swift')
            (folder / 'main.swift').write_text(stubs + '\n\n' + FIXTURE.read_text())
            binary = folder / 'check'
            built = subprocess.run([SWIFTC, '-swift-version', '6', 'LiveController.swift', 'RuntimeStatus.swift',
                                    'main.swift', '-o', str(binary)],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stdout[-4000:] + result.stderr[-2000:])
            self.assertIn('live-countdown-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
