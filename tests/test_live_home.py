"""Exercise the first-class Haejo Live page in the main window with real offscreen AppKit.

setup/ActivityCenter.swift is compiled into a throwaway binary with the fixture
in tests/fixtures/live_home.swift. The window is never shown, the app never
activates and every Live hook is a local counter, so nothing starts Live, opens
a panel, sends, touches the real Haejo store, permissions or Tend.

Set HAEJO_HOME_RENDER_DIR to a temporary folder to also write PNGs of the
unpinned / pinned / on / unavailable modes at 900x600 and 1060x700 in light and
dark; the tests pass without it.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT/'tests/fixtures/live_home.swift'
RENDER_ENV = 'HAEJO_HOME_RENDER_DIR'
MODES = ('unpinned', 'pinned', 'on', 'unavailable')

LIVE_OFF_MAIN = r'''
import AppKit
let app = NSApplication.shared; app.setActivationPolicy(.prohibited)
let center = ActivityCenter(store: ActivityStore(root: URL(fileURLWithPath: CommandLine.arguments[1])), refreshAutomatically: false)
func descendants(_ view: NSView) -> [NSView] { [view] + view.subviews.flatMap(descendants) }
let ids = descendants(center.window!.contentView!).map { $0.accessibilityIdentifier() }
guard ids.contains("haejo.activity.history") else { print("history navigation missing"); exit(1) }
let live = ids.filter { $0 == "haejo.activity.live" || $0.hasPrefix("haejo.live.") }
guard live.isEmpty else { print("Live UI in a Live-off build: \(live)"); exit(1) }
guard !center.window!.isVisible && !NSApp.isActive else { print("window shown"); exit(1) }
print("live-home-off-pass")
'''


def _build(folder, main_source, live):
    folder.mkdir(parents=True)
    shutil.copyfile(ROOT/'setup/ActivityCenter.swift', folder/'ActivityCenter.swift')
    (folder/'main.swift').write_text(main_source)
    flags = ['-D', 'HAEJO_LIVE'] if live else []
    binary = folder/'check'
    built = subprocess.run(['swiftc', *flags, 'ActivityCenter.swift', 'main.swift', '-o', str(binary)],
                           cwd=folder, capture_output=True, text=True, timeout=240)
    return binary, built


@unittest.skipUnless(sys.platform == 'darwin', 'AppKit required')
@unittest.skipUnless(shutil.which('swiftc'), 'swiftc required')
class LiveHomeTests(unittest.TestCase):
    def test_live_page_is_first_class_guarded_and_lays_out_offscreen(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            product = folder/'Haejo'
            (product/'Logs').mkdir(parents=True)
            binary, built = _build(folder/'build', FIXTURE.read_text(), live=True)
            self.assertEqual(0, built.returncode, built.stderr)
            render = os.environ.get(RENDER_ENV, '')
            result = subprocess.run([str(binary), str(product), render],
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(0, result.returncode, result.stderr + result.stdout)
            self.assertIn('live-home-pass', result.stdout)
            # The fake store stays empty: the page wrote nothing on its own.
            self.assertEqual([], [p.name for p in (product/'Logs').iterdir()])
            if render:
                written = {p.name for p in Path(render).glob('live-home-*.png')}
                for mode in MODES:
                    for size in ('900x600', '1060x700'):
                        for look in ('light', 'dark'):
                            self.assertIn(f'live-home-{mode}-{size}-{look}.png', written)

    def test_live_off_build_has_no_live_page(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            product = folder/'Haejo'
            product.mkdir()
            binary, built = _build(folder/'build', LIVE_OFF_MAIN, live=False)
            self.assertEqual(0, built.returncode, built.stderr)
            result = subprocess.run([str(binary), str(product)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stderr + result.stdout)
            self.assertIn('live-home-off-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
