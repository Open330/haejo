"""Haejo Live R4: a page region that scrolls on its own refuses the main scroll.

Real Safari shows a nested scrolling article as a plain AXGroup: no inner
AXScrollArea, one bar for the outer page. tests/fixtures/live_scroll_clipping.swift
compiles the REAL helper/LiveDirective.swift with made-up elements shaped like
the frames measured on the QA pages and prints what HaejoLiveScroll.examine
decided. The check is deny-only: an ordinary page stays ready, the nested page
is refused, and any uncertainty is unreadable or incomplete, never ready.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECTIVE = ROOT / 'helper' / 'LiveDirective.swift'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'live_scroll_clipping.swift'
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


class _Harness:
    result = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            with tempfile.TemporaryDirectory(prefix='haejo-live-clip-') as folder:
                folder = Path(folder)
                shutil.copy(DIRECTIVE, folder / 'LiveDirective.swift')
                shutil.copy(FIXTURE, folder / 'main.swift')
                sdk = ['-sdk', SDK] if Path(SDK).exists() else []
                built = subprocess.run([swiftc(), '-target', TARGET, *sdk, str(folder / 'LiveDirective.swift'),
                                        str(folder / 'main.swift'), '-o', str(folder / 'clip')],
                                       capture_output=True, text=True, timeout=600)
                if built.returncode != 0:
                    cls.error = built.stderr[-4000:]
                    return None
                ran = subprocess.run([str(folder / 'clip')], capture_output=True, text=True, timeout=60)
                if ran.returncode != 0:
                    cls.error = ran.stderr[-4000:]
                    return None
                cls.result = json.loads(ran.stdout)
        return cls.result


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class InnerClippingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _Harness.get()
        if cls.r is None:
            raise AssertionError('fixture failed:\n' + str(_Harness.error))
        cls.s = cls.r['statuses']

    def test_ordinary_pages_stay_ready(self):
        for name in ['normal', 'normal_scrolled_500', 'normal_scrolled_1200', 'normal_rounding',
                     'normal_small_overflow', 'normal_wide_child', 'small_clipped_box', 'article_fits',
                     'many_children_fit']:
            self.assertEqual(self.s[name], 'ready', name)
        self.assertTrue(self.r['normal_has_facts'])

    def test_nested_page_is_refused_at_any_offset(self):
        for name in ['nested', 'nested_inner_scrolled_300', 'nested_inner_scrolled_bottom', 'nested_outer_scrolled',
                     'inner_scroll_area', 'inner_web_area']:
            self.assertEqual(self.s[name], 'nested', name)

    def test_check_applies_only_on_the_page_hit_path(self):
        self.assertEqual(self.s['hit_on_area'], 'ready')
        self.assertEqual(self.s['native'], 'ready')
        # Only synthetic readers leave the geometry out; the AX reader always sets it.
        self.assertEqual(self.s['no_clip_reader_nested'], 'ready')

    def test_uncertainty_is_never_ready(self):
        for name in ['chain_frame_unreadable', 'child_frame_unreadable', 'children_unreadable', 'children_too_many',
                     'chain_step_failed', 'chain_owner_other', 'child_owner_other', 'chain_cycle', 'read_bound']:
            self.assertEqual(self.s[name], 'unreadable', name)
        for name in ['late_in_check', 'stopped_in_check', 'late_in_check_nested']:
            self.assertEqual(self.s[name], 'incomplete', name)
        self.assertGreater(self.r['first_clip_at'], 0)

    def test_refusal_comes_before_the_later_hits(self):
        self.assertEqual(self.r['nested_screen_hits'], 0)
        self.assertEqual(self.r['nested_windows_calls'], 0)
        self.assertEqual(self.r['normal_screen_hits'], 1)
        self.assertEqual(self.r['normal_windows_calls'], 1)

    def test_reads_are_fresh_and_bounded(self):
        once = self.r['normal_clip_reads']
        self.assertGreater(once, 0)
        self.assertEqual(self.r['normal_clip_reads_twice'], 2 * once)

    def test_pure_policy_on_measured_frames(self):
        self.assertFalse(self.r['pure_normal'])
        self.assertTrue(self.r['pure_nested'])
        self.assertTrue(self.r['pure_nested_up'])
        self.assertFalse(self.r['pure_zero_height_ignored'])
        self.assertFalse(self.r['pure_small_container'])
        self.assertFalse(self.r['pure_slack_edge'])
        self.assertTrue(self.r['pure_slack_past'])


def _section(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


class InnerClippingSourceTest(unittest.TestCase):
    """The check's reads, structurally: geometry and roles only."""

    @classmethod
    def setUpClass(cls):
        cls.source = DIRECTIVE.read_text()
        cls.inner = _section(cls.source, 'static func innerClip<Node>', '    struct Read<Node> {')
        cls.frame = _section(cls.source, 'static func clipFrame(_ element: AXUIElement', '\n    }\n')

    def test_check_reads_no_page_text(self):
        for word in ['AXTitle', 'AXSubrole', 'AXValue', 'AXDescription', 'AXURL', 'AXSelected', '.page(',
                     'AXDOM', 'AXRoleDescription']:
            self.assertNotIn(word, self.inner, word)
            self.assertNotIn(word, self.frame, word)
        self.assertIn('batch(element, ["AXPosition", "AXSize"])', self.frame)
        for write in ['AXUIElementSetAttributeValue', 'AXUIElementPerformAction', 'kAXFocused']:
            self.assertNotIn(write, self.inner + self.frame, write)

    def test_ax_reader_always_sets_clip_frame(self):
        reader = _section(self.source, 'static func reader(pid: pid_t, window: AXUIElement, windowID: CGWindowID,',
                          'static func clipFrame(')
        self.assertIn('clipFrame: { clipFrame($0, timeout: $1) })', reader)

    def test_examine_runs_check_after_app_hit_before_window_list(self):
        examine = _section(self.source, 'static func examine<Node>(index: Int, node: Node',
                           'static func observe<Node>(areas:')
        app = examine.index('HaejoLiveHit.within(mine, node')
        check = examine.index('innerClip(hit: mine')
        windows = examine.index('if let windows = reader.windows')
        screen = examine.index('reader.hit(point, hitTime)')
        self.assertLess(app, check)
        self.assertLess(check, windows)
        self.assertLess(windows, screen)


if __name__ == '__main__':
    unittest.main()
