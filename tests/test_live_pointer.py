"""Haejo Live locate pointer: the hit must be what is truly on top.

A small Swift program compiles helper/LiveDirective.swift and drives
HaejoLivePointer with injected hits, owners and window reads (no AX tree, no
cursor, no screen). The helper's wiring is checked structurally. Synthetic
only: this says nothing about what a real window server or app answers.
"""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper'
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


def sdk_args():
    return ['-sdk', SDK] if Path(SDK).exists() else []


def code(path):
    return '\n'.join(line for line in path.read_text().splitlines()
                     if not line.lstrip().startswith(('//', '///')))


HARNESS = r'''
import Foundation
import CoreGraphics

// A fake screen: what is on top at a point, who owns it, which window it is in.
struct Fake { let owner: pid_t?; let window: String? }
let target: pid_t = 42
var out: [String: Any] = [:]

func run(_ top: Fake?, pid: pid_t = target) -> [String: Any] {
    var trace: [String] = []
    let verdict = HaejoLivePointer.topmost(at: CGPoint(x: 150, y: 150), pid: pid,
        hit: { _ in trace.append("hit"); return top },
        owner: { trace.append("owner"); return $0.owner },
        inWindow: { trace.append("window"); return $0.window == "scoped" })
    return ["ok": verdict, "trace": trace]
}

out["same_window"] = run(Fake(owner: target, window: "scoped"))
out["haejo_panel"] = run(Fake(owner: 7, window: "scoped"))
out["menu_panel"] = run(Fake(owner: 9, window: nil))
out["other_window"] = run(Fake(owner: target, window: "other"))
out["missing_window"] = run(Fake(owner: target, window: nil))
out["unknown_owner"] = run(Fake(owner: nil, window: "scoped"))
out["no_hit"] = run(nil)
out["no_scope_pid"] = run(Fake(owner: 0, window: "scoped"), pid: 0)

// Out of frame (or no location): the hit is never asked.
let window = CGRect(x: 100, y: 100, width: 200, height: 100)
var asked = 0
let outside = HaejoLivePointer.sample(window: window, location: { CGPoint(x: 50, y: 150) }) { _ in asked += 1; return true }
let missing = HaejoLivePointer.sample(window: window, location: { nil }) { _ in asked += 1; return true }
let inside = HaejoLivePointer.sample(window: window, location: { CGPoint(x: 150, y: 150) }) { _ in asked += 1; return true }
let refused = HaejoLivePointer.sample(window: window, location: { CGPoint(x: 150, y: 150) }) { _ in false }
out["out_of_frame"] = outside == nil && missing == nil
out["inside"] = inside.map { [Double($0.x), Double($0.y)] } ?? []
out["refused"] = refused == nil
out["asked"] = asked

print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
'''


class LivePointerTopmost(unittest.TestCase):
    result = None
    error = None

    @classmethod
    def run_harness(cls):
        if cls.result is None and cls.error is None:
            compiler = swiftc()
            if compiler is None:
                raise unittest.SkipTest('swiftc unavailable')
            with tempfile.TemporaryDirectory() as folder:
                folder = Path(folder)
                shutil.copy(HELPER / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                (folder / 'main.swift').write_text(HARNESS)
                built = subprocess.run([compiler, '-target', TARGET, *sdk_args(), str(folder / 'LiveDirective.swift'),
                                        str(folder / 'main.swift'), '-o', str(folder / 'harness')],
                                       capture_output=True, text=True, timeout=300)
                if built.returncode != 0:
                    cls.error = built.stderr[-4000:]
                else:
                    ran = subprocess.run([str(folder / 'harness')], capture_output=True, text=True, timeout=60)
                    if ran.returncode != 0:
                        cls.error = ran.stderr[-4000:]
                    else:
                        cls.result = json.loads(ran.stdout)
        if cls.error:
            raise AssertionError(cls.error)
        return cls.result

    def test_same_window_on_top_is_accepted(self):
        r = self.run_harness()['same_window']
        self.assertTrue(r['ok'])
        self.assertEqual(['hit', 'owner', 'window'], r['trace'])

    def test_another_process_on_top_is_refused_before_any_read(self):
        r = self.run_harness()
        for case in ('haejo_panel', 'menu_panel', 'unknown_owner'):
            self.assertFalse(r[case]['ok'], case)
            self.assertEqual(['hit', 'owner'], r[case]['trace'], case)

    def test_same_app_other_or_unread_window_is_refused(self):
        r = self.run_harness()
        for case in ('other_window', 'missing_window'):
            self.assertFalse(r[case]['ok'], case)
            self.assertEqual(['hit', 'owner', 'window'], r[case]['trace'], case)

    def test_no_hit_or_no_scope_is_refused(self):
        r = self.run_harness()
        self.assertEqual({'ok': False, 'trace': ['hit']}, r['no_hit'])
        self.assertEqual({'ok': False, 'trace': []}, r['no_scope_pid'])

    def test_out_of_frame_never_asks_the_screen(self):
        r = self.run_harness()
        self.assertTrue(r['out_of_frame'])
        self.assertEqual([150.0, 150.0], r['inside'])
        self.assertTrue(r['refused'])
        self.assertEqual(1, r['asked'])


class LivePointerWiring(unittest.TestCase):
    def test_live_observe_samples_the_system_wide_topmost_hit(self):
        source = code(HELPER / 'HaejoHelper.swift')
        body = source[source.index('func liveObserve('):source.index('func liveFocusQuietly(')]
        sampled = body[body.index('HaejoLivePointer.sample('):body.index('ProcessInfo.processInfo.systemUptime > deadline')]
        self.assertIn('HaejoLivePointer.topmost(at: point, pid: scope.pid, hit: HaejoLivePointer.systemHit,', sampled)
        self.assertIn('owner: HaejoLivePointer.owner', sampled)
        self.assertNotIn('elementAtPoint', sampled)
        self.assertEqual(1, sampled.count('attr('))
        self.assertIn('attr(hit, kAXWindowAttribute as String)', sampled)
        self.assertIn('return CFEqual(owner, scope.window)', sampled)

    def test_system_hit_reads_nothing_and_sets_no_timeout(self):
        directive = code(HELPER / 'LiveDirective.swift')
        pointer = directive[directive.index('enum HaejoLivePointer'):directive.index('enum HaejoLiveReader')]
        self.assertEqual(1, pointer.count('AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide()'))
        self.assertEqual(1, pointer.count('AXUIElementGetPid('))
        for banned in ('AXUIElementCopyAttributeValue', 'AXUIElementSetMessagingTimeout', 'AXUIElementSetAttributeValue',
                       'AXUIElementPerformAction', 'CGWarp', '.post(', 'CGWindowList', 'addGlobalMonitor',
                       'CGEventTap', 'AXUIElementCreateApplication'):
            self.assertNotIn(banned, pointer, banned)
        self.assertEqual(['CGEvent(source: nil)?.location'], re.findall(r'CGEvent\([^)]*\)[?!]?\.?\w*', pointer))

    def test_shared_element_at_point_is_still_app_scoped(self):
        source = code(HELPER / 'HaejoHelper.swift')
        shared = source[source.index('func elementAtPoint('):source.index('func nativePopupSelectionAnchorMatches(')]
        self.assertIn('AXUIElementCreateApplication(p)', shared)
        self.assertNotIn('SystemWide', shared)


if __name__ == '__main__':
    unittest.main()
