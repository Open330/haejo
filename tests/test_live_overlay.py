"""Haejo Live target highlighter: pure decisions compiled with the real source.

The fixture drives LiveOverlayPolicy/Layout/Lifetime with synthetic window
lists and displays. Nothing here creates a panel or reads the window server.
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
FIXTURE = ROOT / 'tests/fixtures/live_overlay_check.swift'


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


class LiveOverlaySourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_panel_never_takes_focus_or_input(self):
        for required in ('.nonactivatingPanel', 'ignoresMouseEvents = true', 'canBecomeKey: Bool { false }',
                         'canBecomeMain: Bool { false }', 'orderFrontRegardless()', 'hitTest',
                         'backgroundColor = .clear', 'setAccessibilityElement(false)'):
            self.assertIn(required, self.source)
        for forbidden in ('makeKey', 'makeMain', 'activate(', 'NSApp.activate', 'becomeFirstResponder',
                          'orderFront(nil)', 'makeKeyAndOrderFront'):
            self.assertNotIn(forbidden, self.source)

    def test_no_all_spaces_capture_or_privileged_api(self):
        for forbidden in ('canJoinAllSpaces', 'CGWindowListCreateImage', 'ScreenCaptureKit', 'SCStream',
                          'CGDisplayStream', 'kCGWindowName', 'AXIsProcessTrusted', 'AXUIElement',
                          'addGlobalMonitorForEvents', 'CGEventTap', 'CGEvent(', 'Process(', 'NSAppleScript'):
            self.assertNotIn(forbidden, self.source)

    def test_brand_colours_and_motion(self):
        self.assertIn('srgbRed: 250/255, green: 107/255, blue: 59/255', self.source)
        self.assertIn('srgbRed: 27/255, green: 33/255, blue: 28/255', self.source)
        self.assertIn('accessibilityDisplayShouldReduceMotion', self.source)
        self.assertIn('accessibilityDisplayShouldIncreaseContrast', self.source)

    def test_public_api(self):
        self.assertIn('@MainActor\nfinal class LiveOverlay {', self.source)
        self.assertIn('init() {', self.source)
        self.assertIn('func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, '
                      'number: Int? = nil)', self.source)
        self.assertIn('func clear()', self.source)

    def test_no_idle_polling(self):
        # The only loop is the bounded tracker, started by show() or by
        # showMarks() (one loop for whichever is up, never both).
        self.assertNotIn('Timer.scheduledTimer', self.source)
        self.assertNotIn('repeats: true', self.source)
        self.assertEqual(1, self.source.count('Task { @MainActor'))
        self.assertEqual(2, self.source.count('startTracking()') - 1)
        show = self.source[self.source.index('func show(windowID'):self.source.index('func clear()')]
        marks = self.source[self.source.index('@discardableResult\n    func showMarks('):self.source.index('private func end(')]
        self.assertEqual(1, show.count('startTracking()'))
        self.assertEqual(1, marks.count('startTracking()'))

    def test_repeat_wiring(self):
        # show() always asks the model, which evaluates afresh; a kept ring
        # returns before any drawing, a rejection always hides, and only a
        # replaced ring is ordered out and faded in again.
        show = self.source[self.source.index('func show(windowID'):self.source.index('func clear()')]
        self.assertIn('model.show(request, in: environment(for: windowID, screens: screens)', show)
        self.assertIn('live: panel.isVisible && tracker != nil', show)
        self.assertIn('case .keep:\n            return', show)
        self.assertIn('case .reject:\n            hide()', show)
        self.assertNotIn('end(.cleared)', show)
        update, present = show.split('} else {')
        self.assertIn('redraw(', update)
        self.assertNotIn('orderOut', update)
        self.assertIn('panel.orderOut(nil)\n            present(', present)
        redraw = self.source[self.source.index('private func redraw('):self.source.index('private func present(')]
        self.assertNotIn('orderOut', redraw)
        self.assertNotIn('alphaValue', redraw)
        self.assertNotIn('orderFront', redraw)
        model = self.source[self.source.index('struct LiveOverlayModel'):self.source.index('enum LiveOverlayCoordinates')]
        self.assertIn('LiveOverlayPolicy.evaluate(request, in: environment)', model)
        self.assertIn('case .revalidate = shown.lifetime.tick(now: now, currentGeneration: generation)', self.source)

    def test_final_answer_renews_once(self):
        # Previews are the default; the R1 call shape forwards as a preview.
        self.assertIn('var final: Bool = false', self.source)
        self.assertIn('number: number,\n             final: false)', self.source)
        self.assertIn('func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, '
                      'number: Int?,\n              final: Bool) {', self.source)
        step = self.source[self.source.index('enum LiveOverlayStep'):self.source.index('struct LiveOverlayModel')]
        # Only the first final over a non-final ring renews; the decision still comes first.
        self.assertIn('let renew = request.final && !shown.request.final', step)
        self.assertLess(step.index('case .reject(let reason): return .reject(reason)'), step.index('let renew'))
        self.assertIn('? .keep : .update(layout)', step)

    def test_phase_is_drawn_from_the_model(self):
        # The view draws preview or answer from the model's shown ring, on
        # both paths, and a preview never downgrades the answer for one place.
        step = self.source[self.source.index('enum LiveOverlayStep'):self.source.index('struct LiveOverlayModel')]
        self.assertIn('if shown.request.final, !request.final,\n'
                      '           shown.layout.panelFrame == layout.panelFrame, shown.layout.ring == layout.ring '
                      '{ return .keep }', step)
        self.assertLess(step.index('case .reject(let reason): return .reject(reason)'),
                        step.index('if shown.request.final, !request.final'))
        view = self.source[self.source.index('private final class LiveOverlayView'):
                           self.source.index('final class LiveOverlay {')]
        self.assertIn('final = shown.request.final', view)
        self.assertIn('LiveOverlayRingStyle.make(ring: layout.ring', view)
        for name in ('private func redraw(', 'private func present('):
            body = self.source[self.source.index(name):]
            body = body[:body.index('\n    }\n')]
            self.assertIn('view.apply(shown)', body)
        # The ring's number badge is a rounded square in the 18 pt bounds; the
        # survey marks keep their discs, so the two never look alike.
        self.assertIn('static let badgeCorner: CGFloat = 3.5', view)
        badge = view[view.index('guard let center = layout.badgeCenter, let number'):]
        self.assertIn('NSBezierPath(roundedRect: CGRect(x: center.x - d/2, y: center.y - d/2, width: d, height: d)',
                      badge)
        self.assertIn('xRadius: corner, yRadius: corner)', badge)
        ring_view = view[:view.index('private final class LiveOverlayMarkView')]
        self.assertNotIn('ovalIn', ring_view)
        marks = self.source[self.source.index('private final class LiveOverlayMarkView'):]
        self.assertIn('NSBezierPath(ovalIn: disc).fill()', marks)
        # Dashes stand still: no marching animation for reduce motion to stop.
        self.assertNotIn('repeatCount', self.source)

    def test_passive_dock_exception_is_narrow(self):
        # One exact identity, one OS floor, one layer; no tolerance on the frame.
        backdrop = self.source[self.source.index('struct LiveOverlayPassiveBackdrop'):
                               self.source.index('struct LiveOverlayExemption')]
        for required in ('static let bundleIdentifier = "com.apple.dock"',
                         'static let bundlePath = "/System/Library/CoreServices/Dock.app"',
                         'static let executablePath = "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock"',
                         'static let layer = 20', 'static let minimumMajorVersion = 27',
                         'processes.count == 1', 'dock.pid > 0', '!dock.isTerminated', '!dock.isActive',
                         'frontmostPID != dock.pid', 'dock.bundlePath == bundlePath',
                         'dock.executablePath == executablePath'):
            self.assertIn(required, backdrop)
        # URL -> path: plain file URL path, no trimming, resolving or symlink following.
        convert = backdrop[backdrop.index('static func filePath('):]
        self.assertIn('url.isFileURL', convert)
        self.assertIn('return url.path\n', convert)
        for forbidden in ('percentEncoded', 'trimming', 'dropLast', 'hasSuffix', 'hasPrefix', 'resolvingSymlinks',
                          'standardized', 'realpath', 'lowercased', 'caseInsensitive'):
            self.assertNotIn(forbidden, convert)
        self.assertNotIn('path(percentEncoded: false)', self.source)
        policy =self.source[self.source.index('static func passiveExemptions('):
                             self.source.index('static func recheck(')]
        # At most one exact full row per distinct, disjoint display; ambiguous displays drop all.
        for required in ('backdrop.pid != targetPID', 'environment.frontmostPID == targetPID',
                         'displays.allSatisfy(isUsable) else { return [] }',
                         'where a == b || isUsable(a.intersection(b)) { return [] }',
                         'let full = rows.filter { $0.bounds == display }', 'full.count == 1',
                         "rows.filter({ $0.number == row.number }).count == 1",
                         'row.complete', 'row.alpha == 1', '.filter({ $0.frame == row.bounds }).count == 1',
                         'areas.count == 1', 'exemption.area.contains(paint)', 'above == exemption.record',
                         'neighbors: displays.filter { $0 != display }',
                         '!exemption.neighbors.contains(where: { isUsable($0.intersection(paint.insetBy(dx: -1, dy: -1))) })'):
            self.assertIn(required, policy)
        self.assertNotIn('sameFrame(', policy)
        # Unknown shapes still cover first; no layer- or owner-wide skip anywhere.
        covers = policy[policy.index('static func covers('):]
        self.assertLess(covers.index('if above.bounds.isInfinite { return true }'),
                        covers.index('for exemption in exemptions where above == exemption.record'))
        self.assertLess(covers.index('guard above.bounds.intersects(paint) else { return false }'),
                        covers.index('for exemption in exemptions'))
        self.assertNotIn('layer >= ', self.source)
        self.assertNotIn('layer > ', self.source)
        # Ring and marks both go through the one rule.
        self.assertEqual(2, self.source.count('passiveExemptions(above: windowsAbove'))
        self.assertEqual(1, self.source.count('if covers(above, paint: layout.panelFrame, exemptions: exemptions)'))
        self.assertEqual(1, self.source.count('LiveOverlayPolicy.covers($0, paint: badge.panelFrame, exemptions: exemptions)'))
        # Production gathering: paths and state only, rebuilt per check, no launch or names.
        gather = self.source[self.source.index('private static func passiveBackdrop('):
                             self.source.index('private static func screens()')]
        for required in ('operatingSystemVersion.majorVersion', 'runningApplications(withBundleIdentifier:',
                         'LiveOverlayPassiveBackdrop.filePath(app.bundleURL)',
                         'LiveOverlayPassiveBackdrop.filePath(app.executableURL)','app.isTerminated', 'app.isActive', 'visibleFrame'):
            self.assertIn(required, gather)
        for forbidden in ('localizedName', 'openApplication', 'launchApplication', 'activate', 'kCGWindowOwnerName',
                          'kCGWindowName', 'terminate', 'forceTerminate', 'hide()'):
            self.assertNotIn(forbidden, gather)
        environment = self.source[self.source.index('private func environment('):
                                  self.source.index('private static func passiveBackdrop(')]
        self.assertIn('passiveBackdrop: backdrop', environment)
        self.assertEqual(1, self.source.count('CGWindowListCopyWindowInfo('))
        # Pure initializers stay source compatible: the new fields have defaults.
        self.assertIn('var complete: Bool = true', self.source)
        self.assertIn('var passiveBackdrop: LiveOverlayPassiveBackdrop? = nil', self.source)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveOverlayDecisionTests(unittest.TestCase):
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
            self.assertIn('live-overlay-pass', result.stdout)
            # 100 identical previews: one fade-in, no redraw, never hidden.
            self.assertIn('live-overlay-repeat identical=100 fades=1 redraws=0 hides=0 keeps=99', result.stdout)
            # A preview's ring answered at 2.9 s: one in-place redraw, a fresh deadline, no fade.
            self.assertIn('live-overlay-answer at=2.90 deadline=5.90 fades=1 redraws=1 hides-before-expiry=0',
                          result.stdout)
            # Preview -> answer on one place: one redraw, then 50 alternating repeats change nothing.
            self.assertIn('live-overlay-phase flaps=0 fades=1 redraws=1', result.stdout)
            # The macOS 27 Dock backdrop section ran with its negative cases.
            dock = re.search(r'live-overlay-dock refused-processes=(\d+) refused-rows=(\d+) revalidation-ends=(\d+)',
                             result.stdout)
            self.assertIsNotNone(dock, result.stdout)
            processes, rows, ends = map(int, dock.groups())
            self.assertGreaterEqual(processes, 20)
            self.assertGreaterEqual(rows, 20)
            self.assertGreaterEqual(ends, 8)
            # Two stacked displays: one row per display, a disjoint Dock bar, and their refusals.
            dual = re.search(r'live-overlay-dual shown=(\d+) refused=(\d+)', result.stdout)
            self.assertIsNotNone(dual, result.stdout)
            self.assertGreaterEqual(int(dual.group(1)), 9)
            self.assertGreaterEqual(int(dual.group(2)), 22)
            # Directory URL -> exact trusted path (no trailing slash), with refusals.
            urls = re.search(r'live-overlay-dock-url trusted=1 refused=(\d+)', result.stdout)
            self.assertIsNotNone(urls, result.stdout)
            self.assertGreaterEqual(int(urls.group(1)), 7)

    def test_decisions_swift5_mode(self):
        self.build_and_run()

    def test_decisions_swift6_strict_concurrency(self):
        self.build_and_run('-swift-version', '6')


if __name__ == '__main__':
    unittest.main()
