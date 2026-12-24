"""Haejo Live numbered marks: pure decisions compiled with the real overlay source.

The fixture drives LiveOverlayMarksRequest/Policy and LiveOverlayModel with
synthetic window lists and displays. Nothing here creates a panel, reads the
window server or shows anything.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'setup/LiveOverlay.swift'
FIXTURE = ROOT / 'tests/fixtures/live_marks.swift'


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def between(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


class LiveMarksSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_public_api(self):
        self.assertIn('@MainActor\nfinal class LiveOverlay {', self.source)
        self.assertIn('@discardableResult\n    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, '
                      'marks: [[Int]]) -> [Int] {', self.source)
        self.assertIn('var isShowingMarks: Bool { model.marks != nil }', self.source)
        # The ring's own API is unchanged.
        self.assertIn('func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, '
                      'number: Int? = nil)', self.source)
        self.assertIn('func clear() {\n        end(.cleared)\n    }', self.source)

    def test_marks_panels_are_the_ring_panels(self):
        # Same non-activating, mouse-ignoring, current-Space panel as the ring.
        make = between(self.source, 'private static func makePanel()', 'isolated deinit')
        for required in ('.nonactivatingPanel', 'ignoresMouseEvents = true', 'backgroundColor = .clear',
                         'level = .floating', 'setAccessibilityElement(false)',
                         'collectionBehavior = [.transient, .ignoresCycle, .fullScreenAuxiliary]'):
            self.assertIn(required, make)
        self.assertIn('panel = Self.makePanel()', between(self.source, 'init() {', 'private static func makePanel'))
        present = between(self.source, 'private func presentMarks(', 'private func redraw(')
        self.assertIn('let panel = Self.makePanel()', present)
        self.assertIn('orderFrontRegardless()', present)
        self.assertIn('accessibilityDisplayShouldReduceMotion', present)
        self.assertIn('.prefix(LiveOverlayMarksRequest.maximumMarks)', present)
        view = between(self.source, 'private final class LiveOverlayMarkView', 'final class LiveOverlay {')
        self.assertIn('override func hitTest(_ point: NSPoint) -> NSView? { nil }', view)

    def test_one_at_a_time_and_cleanup(self):
        marks = between(self.source, '@discardableResult\n    func showMarks(', 'private func end(')
        # Old ring and old marks go before anything is decided; the shared tracker starts once.
        self.assertLess(marks.index('hide()'), marks.index('model.showMarks('))
        self.assertLess(marks.index('presentMarks('), marks.index('startTracking()'))
        self.assertIn('orderOutMarks()', between(self.source, 'private func hide() {', 'private func orderOutMarks'))
        self.assertIn('orderOutMarks()', between(self.source, 'private func present(', 'private func startTracking'))
        self.assertIn('for entry in markPanels { entry.panel.orderOut(nil) }',
                      between(self.source, 'isolated deinit', 'func show(windowID'))
        # Observers keep working for marks, and only our own panels are skipped.
        self.assertIn('self.model.shown != nil || self.model.marks != nil', between(self.source, 'private func observe(',
                                                                                    'private func stopTracking'))
        environment = between(self.source, 'private func environment(', 'private static func screens')
        self.assertIn('[panel] + markPanels.map(\\.panel)', environment)

    def test_one_window_list_read_per_pass(self):
        tracker = between(self.source, 'private func startTracking()', 'let workspace = NSWorkspace')
        self.assertEqual(1, tracker.count('self.environment(for:'))
        self.assertIn('self.model.revalidate(in: self.environment(for: windowID, screens: screens))', tracker)
        self.assertEqual(1, self.source.count('CGWindowListCopyWindowInfo('))
        self.assertEqual(1, self.source.count('Task { @MainActor'))

    def test_nothing_new_leaves_or_acts(self):
        for forbidden in ('CGWindowListCreateImage', 'kCGWindowName', 'AXUIElement', 'CGEvent', 'addGlobalMonitorForEvents',
                          'addLocalMonitorForEvents', 'NSPasteboard', 'UserDefaults', 'URLSession', 'FileManager',
                          'performClick', 'makeKey', 'activate('):
            self.assertNotIn(forbidden, self.source)

    def test_bounds(self):
        self.assertIn('static let marksDuration: TimeInterval = 5', self.source)
        self.assertIn('static let maximumMarks = 12', self.source)
        self.assertIn('static let numbers = 1...12', self.source)
        self.assertIn('row.allSatisfy({ $0 > -limit && $0 < limit })', self.source)
        # Integer rows from the wire: no abs(), which traps on Int.min.
        parse = between(self.source, 'struct LiveOverlayMarksRequest', 'struct LiveOverlayBadge')
        self.assertNotIn('abs(', parse)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveMarksDecisionTests(unittest.TestCase):
    def build_and_run(self, *flags):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copy2(SOURCE, folder / 'LiveOverlay.swift')
            shutil.copy2(FIXTURE, folder / 'main.swift')
            binary = folder / 'check'
            built = subprocess.run(['swiftc', *flags, 'LiveOverlay.swift', 'main.swift', '-o', str(binary)],
                                   cwd=folder, capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr)
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-marks-pass', result.stdout)
            self.assertIn('live-marks shown=12 gaps=1,3,4,9,12 haejo-panel-left=7,8,11,12 duration=5.0',
                          result.stdout)
            # Dock backdrop: all twelve pass, a menu-bar badge stays out, shapes that are not exact cover.
            self.assertRegex(result.stdout, r'live-marks-dock shown=12 not-exempt=(1\d|[2-9]\d) menu-bar-left=1')
            # Two stacked displays: per-display rows and a disjoint Dock bar pass; the
            # shared-edge and Dock-strip badges stay out; ambiguous shapes cover.
            self.assertRegex(result.stdout, r'live-marks-dual shown=([4-9]|\d\d) refused=(1[1-9]|[2-9]\d) edge-left=1,3')

    def test_decisions_swift5_mode(self):
        self.build_and_run()

    def test_decisions_swift6_strict_concurrency(self):
        self.build_and_run('-swift-version', '6')


if __name__ == '__main__':
    unittest.main()
