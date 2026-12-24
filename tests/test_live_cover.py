"""HaejoLiveCover: other windows over a confirmed live control.

The pure judgement runs on made-up window rows (tests/fixtures/live_cover.swift
built with a copy of helper/LiveDirective.swift in a temporary folder). The
helper glue is checked as source: one window list read of six keys, asked
only inside the two live act guards. Nothing here asks the window server,
reads AX, opens a window or posts an event.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'live_cover.swift'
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


def _code(path):
    return '\n'.join(line for line in path.read_text().splitlines()
                     if not line.lstrip().startswith(('//', '///')))


def run_fixture(directive_source):
    """Builds the fixture with the given LiveDirective.swift text; returns (result, error)."""
    with tempfile.TemporaryDirectory(prefix='haejo-live-cover-') as folder:
        folder = Path(folder)
        (folder / 'LiveDirective.swift').write_text(directive_source)
        shutil.copy(FIXTURE, folder / 'main.swift')
        built = subprocess.run([swiftc(), '-target', TARGET, *sdk_args(), str(folder / 'LiveDirective.swift'),
                                str(folder / 'main.swift'), '-o', str(folder / 'run')],
                               capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
        if built.returncode != 0:
            return None, built.stderr[-4000:]
        ran = subprocess.run([str(folder / 'run')], capture_output=True, text=True, timeout=60,
                             stdin=subprocess.DEVNULL)
        if ran.returncode != 0:
            return None, ran.stderr[-4000:]
        return json.loads(ran.stdout), None


EXPECTED = {
    'only_target': 'clear', 'apart': 'clear', 'behind_target': 'clear',
    'overlap': 'covered', 'touch_right_edge': 'clear', 'touch_top_edge': 'clear', 'touch_corner': 'clear',
    'one_point_in': 'covered', 'half_point_in': 'covered',
    'haejo_panel': 'covered', 'haejo_ring': 'covered', 'same_app_window': 'covered', 'menu_bar_layer': 'covered',
    'alpha_below': 'clear', 'alpha_zero': 'clear', 'alpha_at': 'covered', 'alpha_missing': 'covered',
    'alpha_bool_false': 'covered', 'alpha_negative': 'covered', 'alpha_nan': 'covered', 'alpha_string': 'covered',
    'onscreen_false': 'clear', 'onscreen_missing': 'covered', 'onscreen_number_zero': 'covered',
    'onscreen_string': 'covered',
    'malformed_no_bounds': 'covered', 'malformed_number_zero': 'covered', 'malformed_number_missing': 'covered',
    'malformed_number_bool': 'covered', 'malformed_number_float': 'covered', 'malformed_pid_zero': 'covered',
    'malformed_pid_missing': 'covered', 'malformed_layer_missing': 'covered', 'malformed_layer_float': 'covered',
    'malformed_huge': 'covered', 'malformed_nan': 'covered', 'malformed_bounds_string': 'covered',
    'malformed_zero_size': 'covered',
    'no_rows': 'unknown', 'target_missing': 'unknown', 'target_twice': 'unknown', 'owner_mismatch': 'unknown',
    'target_layer_3': 'unknown', 'target_offscreen': 'unknown', 'target_onscreen_missing': 'unknown',
    'target_onscreen_number': 'unknown', 'target_transparent': 'unknown', 'target_alpha_missing': 'unknown',
    'target_no_bounds': 'unknown', 'window_id_zero': 'unknown', 'pid_zero': 'unknown', 'too_many_rows': 'unknown',
    'areas_empty': 'unknown', 'area_zero': 'unknown', 'area_nan': 'unknown', 'area_outside': 'unknown',
    'area_within_slack': 'clear',
    'pair_covered': 'covered', 'pair_clear': 'clear',
    'core_bottom_strip': 'clear', 'core_covered': 'covered', 'core_touch': 'clear',
}


DOCK_EXPECTED = {
    'dock_ok': 'clear', 'dock_ok_submit': 'clear', 'dock_ok_scroll_core': 'clear',
    'dock_no_reads': 'covered', 'plain_clear_reads_nothing': 'clear', 'plain_unknown_reads_nothing': 'unknown',
    'dock_r3_default': 'covered', 'dock_platform_nil': 'covered',
    'os_26': 'covered', 'os_28': 'clear', 'two_docks': 'covered', 'no_dock_process': 'covered',
    'dock_pid_missing': 'covered', 'dock_pid_is_target': 'covered', 'dock_pid_other': 'covered',
    'bundle_id_wrong': 'covered', 'bundle_id_missing': 'covered', 'bundle_path_wrong': 'covered',
    'bundle_path_slash': 'covered', 'executable_wrong': 'covered', 'executable_missing': 'covered',
    'kernel_path_wrong': 'covered', 'kernel_path_missing': 'covered', 'dock_terminated': 'covered',
    'dock_terminated_unknown': 'covered', 'dock_active': 'covered', 'dock_active_unknown': 'covered',
    'front_is_dock': 'covered', 'front_other': 'covered', 'front_unknown': 'covered',
    'row_other_owner': 'covered', 'row_layer_19': 'covered', 'row_layer_21': 'covered', 'row_layer_0': 'covered',
    'row_shifted': 'covered', 'row_shifted_half': 'covered', 'row_partial': 'covered', 'row_larger': 'covered',
    'row_twice': 'covered', 'row_twice_apart': 'clear', 'row_alpha_missing': 'covered',
    'row_onscreen_missing': 'covered', 'row_onscreen_number': 'covered', 'row_number_missing': 'covered',
    'row_bounds_missing': 'covered',
    'obstacle_in_front': 'covered', 'obstacle_behind_dock': 'covered', 'obstacle_full_frame_other_app': 'covered',
    'obstacle_haejo_panel': 'covered', 'obstacle_dock_strip': 'covered', 'malformed_row_with_dock': 'covered',
    'no_displays': 'covered', 'area_in_menu': 'covered', 'area_on_physical_dock': 'covered',
    'work_is_frame': 'covered', 'work_outside_frame': 'covered', 'display_twice': 'covered',
    'displays_overlap': 'covered', 'display_malformed': 'covered', 'second_display_ok': 'clear',
    'row_on_other_display': 'covered', 'row_per_display': 'clear', 'row_alpha_half': 'covered',
    'row_alpha_near_one': 'covered', 'dock_bottom_only': 'clear',
    'desk_primary': 'clear', 'desk_primary_one_row': 'clear', 'desk_primary_second_no_chrome': 'clear',
    'desk_primary_only_other_row': 'covered', 'desk_primary_twice': 'covered', 'desk_other_twice': 'covered',
    'desk_other_alpha_half': 'covered', 'desk_obstacle': 'covered', 'desk_other_app_full_primary': 'covered',
    'desk_overlap': 'covered', 'desk_area_in_menu': 'covered',
    'desk_second': 'clear', 'desk_second_no_chrome': 'covered', 'desk_second_only_primary_row': 'covered',
    'desk_second_area_on_dock': 'covered', 'desk_cross_display': 'covered',
    'hit_false_first': 'covered', 'hit_false_last': 'covered', 'hit_unknown': 'unknown', 'hit_false_pair': 'covered',
    'hit_stopped': 'unknown', 'hit_slow': 'unknown',
    'confirm_platform_changed': 'unknown', 'confirm_platform_gone': 'unknown', 'confirm_rows_covered': 'covered',
    'confirm_rows_gone': 'unknown', 'confirm_dock_row_renumbered': 'unknown', 'confirm_window_moved': 'unknown',
}


class _Result:
    result = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            cls.result, cls.error = run_fixture((HELPER / 'LiveDirective.swift').read_text())
        return cls.result


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveCoverJudgement(unittest.TestCase):
    def setUp(self):
        self.r = _Result.get()
        self.assertIsNotNone(self.r, _Result.error)

    def test_every_case_has_its_verdict(self):
        self.assertEqual(EXPECTED, self.r['verdicts'])

    def test_only_six_keys_and_names_change_nothing(self):
        self.assertEqual(['kCGWindowNumber', 'kCGWindowOwnerPID', 'kCGWindowLayer', 'kCGWindowAlpha',
                          'kCGWindowBounds', 'kCGWindowIsOnscreen'], self.r['keys'])
        self.assertTrue(self.r['names_ignored'])

    def test_scroll_core_and_control_areas(self):
        self.assertEqual([[476, 401, 48, 48], [0, 85, 30, 30], None, None], self.r['core'])
        field, pair = [300, 300, 160, 28], [300, 360, 90, 30]
        self.assertEqual({'amount': [field], 'amount_ignores_pair': [field], 'amount_no_frame': None,
                          'submit': [field, pair], 'submit_no_pair': None, 'submit_no_frame': None,
                          'scroll': None}, self.r['control_areas'])

    def test_clear_refuses_on_stop_and_reads_once(self):
        c = self.r['clear']
        self.assertEqual((True, False, False), (c['clear'], c['covered'], c['unknown']))
        self.assertFalse(c['no_areas'])
        self.assertFalse(c['stopped_before'])
        self.assertEqual(0, c['reads_when_refused_early'], 'no list read without areas or after a stop')
        self.assertFalse(c['stopped_during'])

    def test_live_guard_integration(self):
        g = self.r['guard']
        self.assertEqual('ok', g['ok'])
        self.assertEqual(2, g['ok_list_reads'], 'before the slow reads and last')
        self.assertEqual(1, g['ok_binding_reads'])
        self.assertEqual('live_foreground_changed', g['covered_first'])
        self.assertEqual(0, g['covered_first_binding_reads'], 'covered: refused before the fresh binding')
        self.assertEqual('live_foreground_changed', g['not_front_skips_list'])
        self.assertEqual(0, g['not_front_list_reads'])
        self.assertEqual('live_foreground_changed', g['covered_during_read'])
        self.assertEqual('live_foreground_changed', g['list_gone_during_read'])
        self.assertEqual('aborted_by_user', g['stop_during_read_wins'])


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveCoverPassiveDock(unittest.TestCase):
    """R4: only the one passive full-display Dock row of macOS 27 may be
    disregarded, and only behind the whole-screen hits and a fresh confirmation."""

    def setUp(self):
        self.r = _Result.get()
        self.assertIsNotNone(self.r, _Result.error)

    def test_every_dock_case_has_its_verdict(self):
        self.assertFalse(self.r['installed_by_default'], 'synthetic runs start with no reads installed')
        self.assertEqual(DOCK_EXPECTED, self.r['dock'])

    def test_reads_happen_only_for_the_second_look(self):
        counts = self.r['dock_counts']
        # [platform reads, whole-screen hits, list re-reads]
        self.assertEqual([2, 9, 1], counts['dock_ok'])
        self.assertEqual([2, 18, 1], counts['dock_ok_submit'])
        self.assertEqual([2, 9, 1], counts['dock_ok_scroll_core'])
        for plain in ('plain_clear_reads_nothing', 'plain_unknown_reads_nothing', 'dock_no_reads'):
            self.assertEqual([0, 0, 0], counts[plain], plain)
        # A rule that fails asks no hit and reads no list again.
        for failed in ('os_26', 'two_docks', 'bundle_path_wrong', 'kernel_path_wrong', 'dock_active', 'front_other',
                       'row_shifted', 'row_twice', 'obstacle_behind_dock', 'area_on_physical_dock', 'work_is_frame',
                       'row_on_other_display', 'row_alpha_half', 'row_alpha_near_one', 'desk_primary_only_other_row',
                       'desk_primary_twice', 'desk_other_twice', 'desk_other_alpha_half', 'desk_obstacle',
                       'desk_other_app_full_primary', 'desk_overlap', 'desk_area_in_menu', 'desk_second_no_chrome',
                       'desk_second_only_primary_row', 'desk_second_area_on_dock', 'desk_cross_display'):
            self.assertEqual([1, 0, 0], counts[failed], failed)
        self.assertEqual([1, 0, 0], counts['dock_platform_nil'])
        # Passing on a real two-display desktop takes the same whole look.
        for passed in ('row_per_display', 'dock_bottom_only', 'desk_primary', 'desk_primary_one_row',
                       'desk_primary_second_no_chrome', 'desk_second'):
            self.assertEqual([2, 9, 1], counts[passed], passed)
        # The first failed hit ends the look: no further hit, no confirmation.
        self.assertEqual([1, 1, 0], counts['hit_false_first'])
        self.assertEqual([1, 4, 0], counts['hit_unknown'])
        self.assertEqual([1, 14, 0], counts['hit_false_pair'])

    def test_points_and_coordinates(self):
        self.assertEqual([18, 1, 1], self.r['dock_points'])
        self.assertEqual([1440, 0, 1920, 1080], self.r['top_left'])

    def test_two_display_desktop_geometry(self):
        # AppKit primary (0,0,2560,1440)/(0,0,2560,1410), second (0,-1440,2560,1440)/(0,-1394,2560,1394).
        self.assertEqual([[0, 0, 2560, 1440], [0, 30, 2560, 1410], [0, 1440, 2560, 1440], [0, 1440, 2560, 1394]],
                         self.r['desk_geometry'])
        # Both well formed; both have chrome (menu bar / bottom Dock); a work area equal to its frame has none.
        self.assertEqual([True, True, True, True, False], self.r['desk_well_formed'])

    def test_scroll_verdict_confirms_with_a_fresh_list(self):
        f = self.r['fresh_list']
        self.assertEqual(('clear', 2), (f['dock_ok'], f['dock_ok_reads']))
        self.assertEqual(('covered', 2), (f['covered_after'], f['covered_after_reads']))
        self.assertEqual(('unknown', 2), (f['gone_after'], f['gone_after_reads']))
        self.assertEqual(('unknown', 2), (f['moved_after'], f['moved_after_reads']))
        self.assertEqual(('clear', 1), (f['plain'], f['plain_reads']), 'plain R3: one read, no second look')
        self.assertEqual(('covered', 1), (f['plain_covered'], f['plain_covered_reads']))
        self.assertEqual(('covered', 1), (f['no_reads'], f['no_reads_reads']))
        self.assertEqual('clear', f['stale_rows_form'], 'the rows-only form cannot see a later change')

    def test_clear_with_reads(self):
        c = self.r['dock_clear']
        self.assertTrue(c['dock_ok'])
        self.assertEqual(2, c['dock_ok_list_reads'], 'once, and once more as the confirmation')
        self.assertTrue(c['plain_ok'])
        self.assertEqual(1, c['plain_ok_list_reads'])
        self.assertFalse(c['dock_stopped'])
        self.assertEqual(0, c['dock_stopped_list_reads'])
        self.assertFalse(c['dock_hit_false'])
        self.assertFalse(c['dock_no_reads'], 'nothing installed: R3 refuses')

    def test_install_is_once_and_the_default_uses_it(self):
        self.assertEqual({'dock': 'clear', 'obstacle': 'covered', 'plain': 'clear', 'clear': 'clear'},
                         self.r['installed_default'])


class LiveCoverDockSource(unittest.TestCase):
    def setUp(self):
        self.directive = _code(HELPER / 'LiveDirective.swift')
        self.helper = _code(HELPER / 'HaejoHelper.swift')
        start = self.directive.index('\nenum HaejoLiveCover {')
        self.block = self.directive[start:self.directive.index('\nenum HaejoLiveScroll {')]

    def test_rule_constants_are_exact(self):
        for needed in ('static let dockBundle = "com.apple.dock"',
                       'static let dockBundlePath = "/System/Library/CoreServices/Dock.app"',
                       'static let dockExecutable = "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock"',
                       'static let dockLayer = 20', 'static let dockFirstMajor = 27',
                       'dock.executablePath == dockExecutable, dock.processPath == dockExecutable',
                       'dock.terminated == false, dock.active == false',
                       'let front = p.frontPID, front == pid, front != dockPID',
                       'guard full.count == 1, let at = full.first else { return nil }',
                       'guard matching.count == 1, let display = matching.first,',
                       'guard holding.count == 1, let affected = holding.first, withChrome(affected) else { return nil }',
                       'let full = rows.filter { front[$0].bounds == affected.frame }',
                       'guard candidate.number != nil, candidate.alpha == 1, candidate.onscreen == true,',
                       '!taken.contains(bounds),', 'p.displays.filter({ $0.frame == bounds }).count == 1 else { return nil }',
                       'display == affected,', 'wellFormed(d) && d.work != d.frame',
                       'let rows = list()\n        return screened(rows: rows, windowID: windowID, pid: pid, areas: areas, '
                       'reads: reads, relist: list,',
                       'areas.allSatisfy({ display.work.contains($0) })',
                       'guard some.count == HaejoLiveHit.fullPoints else { return .unknown }',
                       'guard shown else { return .covered }',
                       'second == first', 'guard again == seen'):
            self.assertIn(needed, self.block, needed)
        for banned in ('NSRunningApplication', 'NSScreen', 'proc_pidpath', 'AXUIElement', 'CGDisplay'):
            self.assertNotIn(banned, self.block, banned)

    def test_helper_reads_and_install(self):
        start = self.helper.index('func liveDockPlatform(')
        reads = self.helper[start:self.helper.index('func liveWindowFrame(')]
        for needed in ('NSRunningApplication.runningApplications(withBundleIdentifier: HaejoLiveCover.dockBundle)',
                       'liveProcessPath(dockPID)', 'proc_pidpath(', 'app.isTerminated', 'app.isActive',
                       'CGDisplayBounds(CGDirectDisplayID(number.uint32Value)) == frame',
                       'operatingSystemVersion.majorVersion', 'nativeFrontmostProcessPID()',
                       'HaejoLivePointer.systemHit(point)', 'guard owner == pid else { return false }',
                       'return CFEqual(window, scope.window)', 'nativeWindowID(scope.window) == windowID'):
            self.assertIn(needed, reads, needed)
        for banned in ('kCGWindowName', 'localizedName', 'CGWindowListCreateImage', 'AXUIElementSetAttributeValue',
                       'AXUIElementPerformAction', 'activate(', 'print(', 'NSLog', 'note(', '.post('):
            self.assertNotIn(banned, reads, banned)
        self.assertEqual(1, self.helper.count('HaejoLiveCover.install('))
        self.assertEqual(1, self.directive.count('HaejoLiveCover.install(') + self.helper.count('HaejoLiveCover.install('))
        self.assertLess(self.helper.index('watchForAbort()\nHaejoLiveCover.install('),
                        self.helper.index('serveLauncher(at: connectPath!)'))


class LiveCoverSource(unittest.TestCase):
    def setUp(self):
        self.directive = _code(HELPER / 'LiveDirective.swift')
        self.helper = _code(HELPER / 'HaejoHelper.swift')
        start = self.directive.index('\nenum HaejoLiveCover {')
        self.block = self.directive[start:self.directive.index('\nenum HaejoLiveScroll {')]

    def test_cover_is_its_own_type_before_scroll(self):
        self.assertLess(self.directive.index('\nenum HaejoLiveCover {'), self.directive.index('\nenum HaejoLiveScroll {'))
        self.assertEqual(1, self.directive.count('enum HaejoLiveCover'))

    def test_cover_block_is_pure_and_reads_no_name(self):
        for banned in ('kCGWindowName', 'kCGWindowOwnerName', 'CGWindowList', 'CGImage', 'SCStream', 'SCScreenshot',
                       'AXUIElement', 'print(', 'NSLog', 'Logger', 'note(', 'FileHandle', 'CGEvent', 'exempt'):
            self.assertNotIn(banned, self.block, banned)
        # Every row read goes through the six keys.
        self.assertEqual(6, len(re.findall(r'raw\[keys\[\d\]\]', self.block)))
        self.assertNotIn('raw[k', self.block.replace('raw[keys[', ''))

    def test_helper_reads_the_list_once_outside_the_glue(self):
        reader = self.helper[self.helper.index('func liveCoverRows('):]
        reader = reader[:reader.index('\n}\n') + 3]
        self.assertIn('CGWindowListCopyWindowInfo([.optionOnScreenAboveWindow, .optionIncludingWindow], id)', reader)
        for banned in ('kCGWindowName', 'Image', 'print(', 'NSLog', 'note('):
            self.assertNotIn(banned, reader, banned)
        self.assertLess(self.helper.index('func liveCoverRows('), self.helper.index('func liveWindowFrame('))
        glue = self.helper[self.helper.index('func liveWindowFrame('):self.helper.index('struct DocumentSelectionProblem')]
        self.assertNotIn('CGWindowListCopyWindowInfo', glue)
        # The two acts' guards, and the scroll reader of the observation and of the recheck.
        self.assertEqual(4, glue.count('liveCoverRows('))
        self.assertEqual(2, self.helper.count('liveCoverRows(snapshot.scope.windowID)'))
        self.assertEqual(1, self.helper.count('rows: { liveCoverRows(scope.id) }'))
        self.assertEqual(1, self.helper.count('rows: { liveCoverRows(now.windowID) }'))

    def test_both_live_acts_judge_cover_in_foreground(self):
        act = self.helper[self.helper.index('func liveAct('):self.helper.index('func liveScrollAct(')]
        scroll = self.helper[self.helper.index('func liveScrollAct('):]
        scroll = scroll[:scroll.index('\n}\n')]
        tail = ('            && HaejoLiveCover.clear(windowID: snapshot.scope.windowID, pid: snapshot.scope.pid, areas: {},\n'
                '                                    list: {{ liveCoverRows(snapshot.scope.windowID) }}, '
                'stopped: liveReadStopped) }},')
        head = 'foreground: { liveForeground(snapshot.scope.pid, pinnedWindow)\n'
        self.assertIn(head + tail.format('coverAreas'), act)
        self.assertIn(head + tail.format('coverCore'), scroll)
        self.assertIn('let coverAreas = HaejoLiveCover.controlAreas(kind: action.kind, control: item.facts.frame,\n'
                      '                                                 paired: paired.flatMap '
                      '{ snapshot.item($0.index)?.facts.frame })', act)
        self.assertIn('let coverCore = HaejoLiveCover.core(of: seen.areaFrame).map { [$0] }', scroll)
        # Defined before the guard that uses them, and the guard before any input.
        self.assertLess(act.index('let coverAreas'), act.index('let guardrail = HaejoLiveGuard('))
        self.assertLess(scroll.index('let coverCore'), scroll.index('let guardrail = HaejoLiveGuard('))
        # The scroll recheck still asks the app and screen hits (examine).
        self.assertIn('HaejoLiveScroll.examine(', scroll)


if __name__ == '__main__':
    unittest.main()
