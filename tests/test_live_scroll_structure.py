"""Haejo Live R3: the scroll observation's structural walk, with pure Swift fakes.

tests/fixtures/live_scroll_structure.swift compiles the REAL
helper/LiveDirective.swift and runs HaejoLiveScroll.collect over made-up trees
(no AX element, app, window, screen, pointer or input): large and deep pages,
every bound exactly and one past, unreadable and unsupported reads, other
processes, cycles, stops, deadlines and a window that changes mid-walk, then
the walk's areas into the production `observe`.

A second small program is cut at test time from the real HaejoHelper.swift
(the shared observation globals, `liveScrollPublish`, and `act`'s own
observation and process gate, never edited) to show that a scroll
observation that was not read whole authorizes nothing.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'live_scroll_structure.swift'
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


def _cut(text, start, end, include_end=True):
    begin = text.index(start)
    stop = text.index(end, begin)
    return text[begin:stop + (len(end) if include_end else 0)]


GATE_START = '    guard obsID == latestObsID else {\n'
GATE_END = '"detail": "obs_id was taken on \\(latestTargetName)"]\n    }\n'


def publish_source():
    helper = (HELPER / 'HaejoHelper.swift').read_text()
    globals_ = _cut(helper, 'var latestObsID: String = ""', 'var latestDocumentToken: String? = nil\n')
    publish = _cut(helper, '@discardableResult\nfunc liveScrollPublish(', '\n}\n')
    act = _cut(helper, 'func act(_ obsID: String, _ target: String', '\n}\n')
    if act.count(GATE_START) != 1 or act.count(GATE_END) != 1:
        raise AssertionError('act keeps one observation gate and one process gate')
    gate = _cut(act, GATE_START, GATE_END)
    return '\n'.join([
        'import Foundation',
        '',
        '// Stand-ins only for types the cut code names; nothing here is AX.',
        'final class AXUIElement {}',
        'struct ObservationContinuation {}',
        'var latestContinuation: ObservationContinuation? = nil',
        'func pid(forBundle target: String) -> pid_t? { target == "com.example.gone" ? nil : 42 }',
        '',
        globals_,
        publish,
        '/// act\'s own gate, cut whole, then its element lookup by index.',
        'func ordinaryGate(_ obsID: String, _ target: String, index: Int) -> String {',
        '    let gated: [String: Any]? = {',
        gate + '        return nil',
        '    }()',
        '    if let gated { return gated["error"] as? String ?? "refused" }',
        '    return latestElements.indices.contains(index) ? "ok" : "no_element"',
        '}',
        '',
        'var out: [String: Any] = [:]',
        'let first = AXUIElement()',
        '// An earlier observation, usable.',
        'let before = liveScrollPublish(pid: 42, start: 1.5, target: "com.example.app", elements: [first])',
        'let generation0 = latestElementGeneration',
        'out["before"] = ordinaryGate(before, "com.example.app", index: 0)',
        '// The scroll path\'s first step: nothing earlier stays usable.',
        'let cleared = liveScrollPublish(pid: -1, start: nil, target: "", elements: [])',
        'out["earlier_after_clear"] = ordinaryGate(before, "com.example.app", index: 0)',
        'out["cleared_id"] = ordinaryGate(cleared, "com.example.app", index: 0)',
        'out["cleared_state"] = ["pid": Int(latestTargetPID), "elements": latestElements.count,',
        '                        "start": latestProcessStart == nil, "name": latestTargetName,',
        '                        "token": latestDocumentToken == nil, "continuation": latestContinuation == nil,',
        '                        "generation_changed": latestElementGeneration != generation0]',
        '// A whole walk: its areas only, indices 0..<n.',
        'let areas = [AXUIElement(), AXUIElement()]',
        'let walked = liveScrollPublish(pid: 42, start: 1.5, target: "com.example.app", elements: areas)',
        'out["walked_first"] = ordinaryGate(walked, "com.example.app", index: 0)',
        'out["walked_second"] = ordinaryGate(walked, "com.example.app", index: 1)',
        'out["walked_past"] = ordinaryGate(walked, "com.example.app", index: 2)',
        'out["walked_same_elements"] = latestElements.count == 2 && latestElements[0] === areas[0] && latestElements[1] === areas[1]',
        'out["walked_state"] = ["pid": Int(latestTargetPID), "start": latestProcessStart ?? -1, "name": latestTargetName]',
        '// A walk not read whole (or a scope no longer pinned): an observation of nothing.',
        'let cut = liveScrollPublish(pid: -1, start: nil, target: "", elements: [])',
        'out["walked_after_cut"] = ordinaryGate(walked, "com.example.app", index: 0)',
        'out["cut_id"] = ordinaryGate(cut, "com.example.app", index: 0)',
        'out["ids"] = [before, cleared, walked, cut]',
        'let data = try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])',
        'FileHandle.standardOutput.write(data)',
        ''])


def _build_and_run(folder, sources, name):
    sdk = ['-sdk', SDK] if Path(SDK).exists() else []
    built = subprocess.run([swiftc(), '-O', '-target', TARGET, *sdk, *[str(s) for s in sources],
                            '-o', str(folder / name)], capture_output=True, text=True, timeout=600)
    if built.returncode != 0:
        return None, built.stderr[-4000:]
    ran = subprocess.run([str(folder / name)], capture_output=True, text=True, timeout=120)
    if ran.returncode != 0:
        return None, ran.stderr[-4000:]
    return json.loads(ran.stdout), None


class _Harness:
    result = None
    publish = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            with tempfile.TemporaryDirectory(prefix='haejo-live-structure-') as folder:
                folder = Path(folder)
                shutil.copy(HELPER / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                shutil.copy(FIXTURE, folder / 'main.swift')
                cls.result, cls.error = _build_and_run(
                    folder, [folder / 'LiveDirective.swift', folder / 'main.swift'], 'structure')
                if cls.error is None:
                    seam = folder / 'publish'
                    seam.mkdir()
                    (seam / 'main.swift').write_text(publish_source())
                    cls.publish, cls.error = _build_and_run(seam, [seam / 'main.swift'], 'publish')
        return cls.result


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveScrollStructure(unittest.TestCase):
    def setUp(self):
        self.out = _Harness.get()
        self.assertIsNotNone(self.out, _Harness.error)
        self.assertIsNotNone(_Harness.publish, _Harness.error)
        self.cases = self.out['cases']

    def outcome(self, name):
        return self.cases[name]['outcome']

    def assert_nothing(self, name, outcome):
        case = self.cases[name]
        self.assertEqual(outcome, case['outcome'], name)
        self.assertEqual([], case['areas'], name + ': an incomplete walk keeps no area')

    def test_a_page_safari_has_not_given_yet_is_told_apart(self):
        web = self.out['web_content']
        for name in ('cold_group_without_children', 'web_area_without_content', 'unreadable_while_given',
                     'unread_window', 'unread_split', 'unread_tabs', 'unread_tab_children', 'late_reads'):
            self.assertIs(True, web[name], name)
        for name in ('long_page', 'short_page', 'start_page', 'other_shape', 'group_with_several'):
            self.assertIs(False, web[name], name)
        self.assertLess(web['long_page_reads'], 12, 'a page that is there costs a few reads')

    def test_the_wait_for_a_page_only_reads_and_ends(self):
        web = self.out['web_content']
        self.assertEqual({'ready': True, 'asked': 1, 'waited': 0}, web['wait_at_once'])
        self.assertIs(True, web['wait_measured']['ready'], 'macOS 27.3 took up to 1.45 s')
        self.assertIs(False, web['wait_never']['ready'])
        self.assertAlmostEqual(2.5, web['wait_never']['waited'], delta=0.1)
        self.assertEqual((False, 3), (web['wait_stopped']['ready'], web['wait_stopped']['asked']))
        self.assertEqual(1, web['late_reads_count'], 'out of time or stopped: not one more read')
        # One directive's looks share the wait: a page that never comes costs it once,
        # and a later look still sees a page that did.
        self.assertEqual([False, False, True], web['wait_shared']['ready'])
        self.assertLess(web['wait_shared']['waited'], 2.5 + 2 * 0.25 + 0.2)
        self.assertEqual(0, web['wait_shared']['left'])

    def test_every_live_look_waits_and_a_missing_page_is_never_complete(self):
        glue = (HELPER / 'HaejoHelper.swift').read_text()
        look = _cut(glue, 'func liveObserve(', '\n}\n')
        wait = look.index('let pageReady = livePageReady(scope, connection)')
        self.assertLess(look.index('ensureVisibleControl('), wait, 'the outline is up before any read')
        self.assertLess(wait, look.index('let reply = observe('))
        self.assertIn('var complete = pageReady && ', look)
        scroll = _cut(glue, 'func liveScrollSnapshot(', '\n}\n')
        wait = scroll.index('let pageReady = livePageReady(scope, connection)')
        self.assertLess(scroll.index('ensureVisibleControl('), wait)
        self.assertLess(wait, scroll.index('HaejoLiveScroll.collect('))
        self.assertIn('let walked = pageReady && structure.outcome == .complete', scroll)
        page = _cut(glue, 'func livePageReady(', '\n}\n')
        self.assertIn('stopped: liveReadStopped', page)
        self.assertIn('left: &connection.pageWait,', page)
        self.assertIn('guard !liveReadStopped(), let timeout = HaejoLiveAncestry.budget(now: clock(), deadline: deadline)', page)
        for word in ('SetAttribute', 'PerformAction', 'CGEvent'):
            self.assertNotIn(word, page)

    def test_large_deep_and_wide_pages_are_read_whole(self):
        for name in ('large_page', 'wide_40'):
            case = self.cases[name]
            self.assertEqual('complete', case['outcome'], name)
            self.assertEqual([case['main']], case['areas'], name)
            self.assertEqual(case['total'], case['nodes'], name)
            self.assertGreater(case['nodes'], 2_500, 'past the ordinary walk')
        self.assertLessEqual(self.cases['wide_40']['simulated_ms'], 2_000)

    def test_no_eligible_area_is_skipped(self):
        for name, extra in (('nested_deep', 'inner'), ('peer_last', 'peer'), ('sheet_last_sibling', 'inner')):
            case = self.cases[name]
            self.assertEqual('complete', case['outcome'], name)
            self.assertEqual([case['main'], case[extra]], case['areas'], name)
        exact = self.cases['depth_exact']
        self.assertEqual('complete', exact['outcome'])
        self.assertIn(exact['deep_area'], exact['areas'], 'an area at the deepest allowed level')
        order = self.cases['document_order']
        self.assertEqual(order['expected_areas'], order['areas'])
        self.assertEqual([0, 1, 2, 4, 3, 0], order['read_order'], 'first child first, then the window again')

    def test_unreadable_reads_end_the_walk_and_leaves_do_not(self):
        for name, outcome in (('role_missing_mid', 'unreadable:role'), ('role_empty_mid', 'unreadable:role'),
                              ('children_failed', 'unreadable:children'), ('cardinality', 'unreadable:count'),
                              ('root_not_window', 'unreadable:root')):
            self.assert_nothing(name, outcome)
        leaf = self.cases['children_unsupported_leaf']
        self.assertEqual('complete', leaf['outcome'])
        self.assertEqual([leaf['main']], leaf['areas'])

    def test_long_lists_are_counted_again(self):
        self.assertEqual(('complete', 0), (self.outcome('count_check_255'), self.cases['count_check_255']['counts']))
        self.assertEqual(('complete', 1), (self.outcome('count_check_256'), self.cases['count_check_256']['counts']))
        self.assertGreaterEqual(self.cases['large_page']['counts'], 1)

    def test_every_bound_exactly_and_one_past(self):
        self.assertEqual('complete', self.outcome('node_cap_exact'))
        self.assertEqual(40_000, self.cases['node_cap_exact']['nodes'])
        self.assert_nothing('node_cap_past', 'truncated:nodes')
        self.assert_nothing('depth_one_past', 'truncated:depth')
        self.assert_nothing('depth_past', 'truncated:depth')
        self.assertEqual('complete', self.outcome('children_exact'))
        self.assertEqual(4_000, self.cases['children_exact']['group_children'])
        self.assertIn(self.cases['children_exact']['peer'], self.cases['children_exact']['areas'])
        self.assert_nothing('children_past', 'truncated:children')
        self.assertEqual(4_001, self.cases['children_past']['group_children'])
        self.assertEqual('complete', self.outcome('areas_exact'))
        self.assertEqual(512, len(self.cases['areas_exact']['areas']))
        self.assert_nothing('areas_past', 'truncated:areas')

    def test_time_and_stops_win(self):
        self.assert_nothing('late_on_last', 'late')
        self.assertEqual(self.cases['late_on_last']['reads_needed'], self.cases['late_on_last']['messages'])
        self.assert_nothing('late_before_start', 'late')
        self.assertEqual(0, self.cases['late_before_start']['messages'])
        for name in ('stop_mid', 'stop_before_start', 'stop_at_last_read'):
            self.assert_nothing(name, 'stopped')
            self.assertEqual(0, self.cases[name]['reads_after_stop'], name + ': nothing read after the stop')
        self.assertEqual(0, self.cases['stop_before_start']['messages'])
        self.assertEqual(5_000, self.cases['stop_mid']['messages'])
        self.assertEqual('complete', self.outcome('cost_50us'))
        self.assertLessEqual(self.cases['cost_50us']['simulated_ms'], 2_000)
        self.assert_nothing('cost_200us', 'late')
        self.assertLess(self.cases['overhead_wall']['wall_ms'], 1_000, 'the walk itself is cheap')
        self.assertEqual('complete', self.outcome('overhead_wall'))

    def test_every_node_is_the_target_process(self):
        for name in ('foreign_process', 'foreign_root', 'owner_unknown', 'pid_zero'):
            self.assert_nothing(name, 'unreadable:process')
        self.assertEqual(0, self.cases['pid_zero']['messages'])
        self.assertEqual(0, self.cases['foreign_root']['messages'], 'the root is checked before it is read')

    def test_cycles_and_shared_nodes_are_read_once(self):
        case = self.cases['cycle_and_shared']
        self.assertEqual('complete', case['outcome'])
        self.assertEqual([case['main']], case['areas'])
        self.assertEqual(case['distinct_reads'], case['node_reads'])
        self.assertEqual(case['total'], case['nodes'])

    def test_the_window_is_read_again_at_the_end(self):
        self.assert_nothing('root_changed', 'unreadable:changed')
        self.assert_nothing('root_reordered', 'unreadable:changed')
        self.assert_nothing('root_reread_failed', 'unreadable:children')
        large = self.cases['large_page']
        self.assertEqual(large['nodes'] + large['counts'] + 1, large['messages'], 'one message per node, the counts, the window again')

    def test_the_observation_never_judges_a_walk_that_was_not_whole(self):
        judged = self.out['judged']
        for name, walk in (('oversized_new_scroll_cut', 'truncated:nodes'),
                           ('new_scroll_mid_walk', 'unreadable:changed'), ('stopped_mid_walk', 'stopped')):
            self.assertEqual({'walk': walk, 'status': 'incomplete', 'lookups': 0, 'area_reads': 0}, judged[name], name)
        for name in ('second_main_found', 'nested_large_deep'):
            self.assertEqual({'walk': 'complete', 'status': 'ambiguous', 'lookups': 2, 'area_reads': 2}, judged[name], name)
        self.assertEqual({'walk': 'complete', 'status': 'none', 'lookups': 0, 'area_reads': 0}, judged['no_area'])
        sidebar = judged['main_and_sidebar']
        self.assertEqual('complete', sidebar['walk'])
        self.assertNotIn(sidebar['status'], ('ready', 'ambiguous', 'incomplete'), 'examined, and a stub path is never ready')

    # Safari's one WebKit wrapper (macOS 27): walked through only when verified whole.

    def test_wrapper_images_are_exact(self):
        images = self.out['images']
        for name in ('safari_exact', 'web_canonical', 'web_real_path', 'web_versioned', 'web_incoming'):
            self.assertTrue(images[name], name)
        for name in ('safari_no_bundle', 'safari_other_bundle', 'safari_applications_path', 'safari_other_real',
                     'safari_nil', 'web_unresolved', 'web_other_real', 'web_copied', 'web_networking',
                     'web_is_safari', 'safari_is_web', 'web_nil',
                     'web_incoming_unresolved', 'web_incoming_path_os_real', 'web_os_path_incoming_real',
                     'web_canonical_incoming_real', 'web_versioned_incoming_real', 'web_versioned_unresolved',
                     'web_versioned_self_real', 'web_canonical_self_real', 'web_other_cryptex',
                     'web_incoming_prefixed', 'web_incoming_suffixed', 'web_incoming_traversal',
                     'web_incoming_networking', 'safari_incoming_web'):
            self.assertFalse(images[name], name)

    def test_verified_wrapper_is_walked_through_never_kept(self):
        for name in ('webkit_wrapper', 'webkit_wrapper_kernel_real_path', 'webkit_wrapper_incoming_cryptex',
                     'webkit_wrapper_large_page'):
            case = self.cases[name]
            self.assertEqual('complete', case['outcome'], name)
            self.assertEqual([case['area']], case['areas'], name + ': the child area, never the wrapper')
            self.assertNotIn(case['group'], case['areas'], name)
            self.assertEqual(case['total'] - 1, case['nodes'], name + ': every node but the application, nothing skipped')
            # One verification while walking and one again at the end, eleven bounded reads each.
            self.assertEqual(22, case['wrapper_reads'], name)
            self.assertEqual(4, case['group_reads'], name)
            self.assertEqual(case['nodes'] + case['counts'] + 1 + 22, case['messages'], name)
        self.assertGreater(self.cases['webkit_wrapper_large_page']['nodes'], 20_000)
        plain = self.cases['plain_safari_with_wrapper_reader']
        self.assertEqual('complete', plain['outcome'])
        self.assertEqual([plain['main']], plain['areas'])
        self.assertEqual((0, 0), (plain['wrapper_reads'], plain['image_calls']), 'no other process: nothing extra read')
        self.assertEqual(self.cases['large_page']['messages'], plain['messages'])

    def test_anything_but_the_exact_wrapper_stays_blocked(self):
        names = (
            'wrapper_reader_absent', 'target_not_safari', 'target_safari_bundle_missing', 'target_image_unreadable',
            'foreign_not_webcontent', 'foreign_webcontent_copied', 'foreign_image_unreadable', 'foreign_is_safari_image',
            'foreign_incoming_path_os_real', 'foreign_incoming_unresolved',
            'group_owner_unknown', 'image_changes_on_recheck',
            'wrapper_one_deeper', 'wrapper_one_shallower', 'lineage_tab_is_group', 'lineage_split_is_group',
            'lineage_holder_is_sheet', 'lineage_holder_is_scroll_area', 'lineage_tab_foreign', 'lineage_parent_mismatch',
            'window_parent_not_application', 'window_parent_foreign', 'window_parent_missing', 'window_frame_unreadable',
            'group_is_scroll_area', 'group_is_web_area', 'group_parent_mismatch', 'group_window_mismatch',
            'group_window_missing', 'group_top_level_mismatch', 'group_frame_shifted', 'group_frame_smaller',
            'group_frame_unreadable', 'group_two_children', 'group_no_children', 'group_read_fails',
            'group_walk_read_other_child', 'group_walk_read_two_children',
            'child_foreign', 'child_is_group', 'child_parent_mismatch', 'child_window_mismatch',
            'child_extra_horizontal_bar', 'child_two_web_areas', 'child_no_bar', 'child_web_area_foreign',
            'child_bar_foreign', 'child_bar_parent_mismatch', 'child_is_the_window',
            'group_children_change_on_reread', 'child_children_reordered_on_reread', 'group_frame_moves_before_end',
            'group_child_changes_before_end',
            'second_wrapper', 'foreign_under_child', 'foreign_in_page_deep', 'foreign_toolbar_button',
            'foreign_other_process_same_place')
        for name in names:
            self.assert_nothing(name, 'unreadable:process')
        # Not even looked at: no verifier, an owner that cannot be read, the wrong
        # depth, a foreign node above the wrapper's place, or below an accepted one.
        for name in ('wrapper_reader_absent', 'group_owner_unknown', 'wrapper_one_deeper', 'wrapper_one_shallower',
                     'lineage_tab_foreign', 'foreign_toolbar_button'):
            self.assertEqual(0, self.cases[name]['wrapper_reads'], name)
        # Identity first: a wrong process is refused before any AX read of it.
        for name in ('target_not_safari', 'target_safari_bundle_missing', 'target_image_unreadable',
                     'foreign_not_webcontent', 'foreign_webcontent_copied', 'foreign_image_unreadable',
                     'foreign_is_safari_image', 'foreign_other_process_same_place',
                     'foreign_incoming_path_os_real', 'foreign_incoming_unresolved'):
            self.assertEqual(0, self.cases[name]['wrapper_reads'], name)
        # A change after the walk's check is caught by the check again at the end.
        for name in ('group_frame_moves_before_end', 'group_child_changes_before_end'):
            self.assertGreater(self.cases[name]['wrapper_reads'], 11, name)
        # A second wrapper or a foreign node under the accepted one: the first passed, the rest did not.
        for name in ('second_wrapper', 'foreign_under_child', 'foreign_in_page_deep'):
            self.assertEqual(11, self.cases[name]['wrapper_reads'], name)

    def test_wrapper_time_and_stops_win(self):
        timing = self.out['webkit_timing']
        self.assertGreater(timing['first'], 1)
        for name in ('stop_in_verification', 'stop_in_end_check'):
            self.assert_nothing(name, 'stopped')
            self.assertEqual(0, self.cases[name]['reads_after_stop'], name)
        for name in ('late_in_verification', 'late_on_end_check'):
            self.assert_nothing(name, 'late')
        # Stopped once the second wrapper read is done (stop at first + 2 messages): none after.
        self.assertEqual(timing['first'] + 2, self.cases['stop_in_verification']['messages'])
        self.assertEqual(timing['total'] - 1, self.cases['stop_in_end_check']['messages'])

    def test_the_observation_judges_the_wrapped_area_only(self):
        judged = self.out['judged']
        wrapped = judged['safari_webkit_wrapper']
        self.assertEqual('complete', wrapped['walk'])
        self.assertEqual((2, 2), (wrapped['lookups'], wrapped['area_reads']), 'one area, examined')
        self.assertNotIn(wrapped['status'], ('ready', 'ambiguous', 'incomplete'), 'a stub path is never ready')
        self.assertEqual({'walk': 'unreadable:process', 'status': 'incomplete', 'lookups': 0, 'area_reads': 0},
                         judged['safari_webkit_wrapper_shifted'])

    def test_wrapper_rule_in_source(self):
        directive = (HELPER / 'LiveDirective.swift').read_text()
        scroll = directive[directive.index('enum HaejoLiveScroll {'):]
        for needed in (
                'static let safariBundle = "com.apple.Safari"',
                'static let safariImage = "/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari"',
                '"/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"',
                '"/System/Volumes/Preboot/Cryptexes/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"',
                '"/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"',
                '"/System/Volumes/Preboot/Cryptexes/Incoming/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"',
                'return webContentPairs.contains { $0.path == path && $0.real == real }',
                'static let wrapperDepth = 4',
                'static let wrapperLineage = ["AXWindow", "AXSplitGroup", "AXTabGroup", "AXGroup"]'):
            self.assertIn(needed, scroll, needed)
        collect = scroll[scroll.index('static func collect<Node>('):scroll.index('    enum Fit')]
        # The ordinary owner guard stays for every node but the one verified wrapper.
        self.assertIn('guard reader.owner(node) == pid else { return end(.unreadable("process")) }', collect)
        self.assertIn('wrapped == nil, depth == wrapperDepth', collect)
        self.assertIn('guard role == "AXGroup", kids.count == 1, reader.same(kids[0], throughChild)', collect)
        self.assertEqual(2, collect.count('wrapperChild('), 'checked while walking and again at the end')
        ax = scroll[scroll.index('enum HaejoLiveScrollAX'):]
        read = ax[ax.index('static func wrapperRead('):ax.index('static func processImage(')]
        self.assertIn('HaejoLiveReader.bounded(element, timeout: timeout) {', read)
        self.assertEqual(1, read.count('batch('))
        for banned in ('AXTitle', 'AXValue"', 'AXDescription', 'AXURL', 'AXDocument', 'AXIdentifier', 'AXActions',
                       'SetAttributeValue', 'PerformAction', 'CopyElementAtPosition'):
            self.assertNotIn(banned, read, banned)
        image = ax[ax.index('static func processImage('):ax.index('static func reader(')]
        self.assertIn('if real == HaejoLiveScroll.safariImage {', image, 'no bundle is read for any other image')

    def test_an_observation_not_read_whole_authorizes_nothing(self):
        p = _Harness.publish
        self.assertEqual('ok', p['before'])
        self.assertEqual('stale_observation', p['earlier_after_clear'])
        self.assertEqual('target_mismatch', p['cleared_id'])
        self.assertEqual({'pid': -1, 'elements': 0, 'start': True, 'name': '', 'token': True, 'continuation': True,
                          'generation_changed': True}, p['cleared_state'])
        self.assertEqual(('ok', 'ok', 'no_element'), (p['walked_first'], p['walked_second'], p['walked_past']))
        self.assertTrue(p['walked_same_elements'])
        self.assertEqual({'pid': 42, 'start': 1.5, 'name': 'com.example.app'}, p['walked_state'])
        self.assertEqual('stale_observation', p['walked_after_cut'])
        self.assertEqual('target_mismatch', p['cut_id'])
        ids = p['ids']
        self.assertEqual(len(ids), len(set(ids)), 'every publish is a new observation')
        for obs in ids:
            self.assertRegex(obs, r'^s[0-9A-F]{8}$')


if __name__ == '__main__':
    unittest.main()
