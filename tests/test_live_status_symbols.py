"""Kept status images of the real Haejo Live panel draw exactly like new ones (test only).

Builds tests/fixtures/live_status_symbols.swift with a temporary copy of
setup/LiveController.swift and the stubs of live_controller_check.swift, as
tests/test_live_panel_render.py does. Offscreen, activation policy
.prohibited, synthetic target and replies, nothing confirmed.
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
FIXTURE = ROOT / 'tests/fixtures/live_status_symbols.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
MAIN_MARK = '\n// @@ main\n'
STUB_END = '@MainActor func run()'
UNAVAILABLE = 3


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


class LiveStatusSymbolSourceTests(unittest.TestCase):
    def test_fixture_stays_offscreen(self):
        source = code(FIXTURE.read_text())
        for forbidden in ('orderFront', 'makeKey', '.run()', 'activate(', '.show()', 'currentTarget', 'installWatchers',
                          'CGWindowList', 'NSScreen', 'AXUIElement', 'AVAudio', 'SFSpeech', 'addGlobalMonitor',
                          'addLocalMonitor', 'Process(', 'NSWorkspace', 'URLSession', 'NSEvent', 'performClick',
                          'sendAction', 'confirm(byPointer', 'advance('):
            self.assertNotIn(forbidden, source)
        for required in ('.prohibited', 'cacheDisplay', 'CGSessionCopyCurrentDictionary', 'isVisible'):
            self.assertIn(required, source)
        self.assertIn(MAIN_MARK, FIXTURE.read_text())
        self.assertIn(STUB_END, STUBS.read_text())

    def test_only_status_images_are_kept(self):
        source = code(CONTROLLER.read_text())
        # Two roles, typed keys; both images go through the kept set, nothing else does.
        self.assertIn('case chip(symbol: String, tone: LiveChipView.Tone)', source)
        self.assertIn('case notice(symbol: String, tone: LiveNotice.Tone)', source)
        self.assertEqual(2, source.count('statusImage(.'))
        self.assertNotIn('chipIcon.image =', source)
        self.assertNotIn('noticeIcon.image =', source)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveStatusSymbolRunTests(unittest.TestCase):
    def test_kept_images_draw_like_new_ones(self):
        companion, main = FIXTURE.read_text().split(MAIN_MARK, 1)
        stubs = STUBS.read_text().split(STUB_END, 1)[0]
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / 'LiveController.swift').write_text(CONTROLLER.read_text() + '\n' + companion)
            (folder / 'main.swift').write_text(stubs + '\n' + main)
            shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
            flags = ['-swift-version', '6'] + (['-target', target()] if target() else [])
            built = subprocess.run([SWIFTC, *flags, 'RuntimeStatus.swift', 'LiveController.swift', 'main.swift',
                                    '-o', 'symbols'], cwd=folder, capture_output=True, text=True, timeout=600,
                                   stdin=subprocess.DEVNULL)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            ran = subprocess.run([str(folder / 'symbols')], cwd=folder, stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, timeout=180)
        if ran.returncode == UNAVAILABLE and 'appkit-unavailable' in ran.stdout:
            self.skipTest('no GUI session for headless AppKit drawing')
        self.assertEqual(0, ran.returncode, ran.stdout[-4000:] + ran.stderr[-2000:])
        self.assertIn('failures 0', ran.stdout)
        self.assertRegex(ran.stdout, r'reused [1-9]\d* ')


if __name__ == '__main__':
    unittest.main()
