"""Haejo Live R3: the helper's one vertical scroll, with pure Swift fakes.

tests/fixtures/live_scroll_helper.swift compiles the REAL
helper/LiveDirective.swift with made-up elements only (no AX tree, app,
screen, pointer or input) and prints what HaejoLiveScroll decided: the
observation's status for every shape of window, the binding, the exact wire,
the private flag's admission, the one write with its single read back, and
the recheck before it. The helper's wiring of the same pieces is checked
structurally, as tests/test_live_helper.py does for R2.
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
FIXTURE = ROOT / 'tests' / 'fixtures' / 'live_scroll_helper.swift'
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'
E = 'ab' * 16


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


# The serve seam, cut from the real sources at test time (never edited):
# serve's admission switch and its encoding, ParallelSession.respond's own
# timing lines after `handle`, and withAbortSource. Only `handle` is scripted.
SERVE_ENCODE = ('            if var out = try? JSONSerialization.data(withJSONObject: withAbortSource(reply)) {\n'
                '                out.append(0x0A)\n'
                '                writeAll(fd, out)\n'
                '            }\n')
SESSION_TAIL_START = '        var reply=handle(msg)\n'
SESSION_TAIL_END = '        return reply\n    }\n}\n'


def seam_parts():
    helper = (HELPER / 'HaejoHelper.swift').read_text()
    serve = helper[helper.index('@Sendable func serve(connection fd: Int32)'):helper.index('@Sendable func runtimeOutcome')]
    switch = serve[serve.index('            let reply: [String: Any]\n'):
                   serve.index('            if tracked {\n                RuntimePublisher.shared.note(.init(phase:"waiting"')]
    if serve.count(SERVE_ENCODE) != 1:
        raise AssertionError('serve encodes each reply once, through withAbortSource')
    abort = helper[helper.index('func withAbortSource(_ reply: [String: Any]) -> [String: Any] {'):]
    abort = abort[:abort.index('\n}\n') + 3]
    session = (HELPER / 'ParallelWindows.swift').read_text()
    respond = session[session.index('    func respond(_ request:[String:Any],connection:Int32) -> [String:Any] {'):]
    tail = respond[respond.index(SESSION_TAIL_START):respond.index(SESSION_TAIL_END) + len('        return reply\n')]
    return switch, abort, tail


def seam_source():
    switch, abort, tail = seam_parts()
    encode = SERVE_ENCODE.replace('writeAll(fd, out)', 'return out')
    return '\n'.join([
        'import Foundation',
        '',
        'struct SeamAbortState { var source = "menu"; var isStopped = false }',
        'var abortState = SeamAbortState()',
        '',
        abort,
        'final class FakeSession {',
        '    var handler: ([String: Any]) -> [String: Any] = { _ in [:] }',
        '    func handle(_ msg: [String: Any]) -> [String: Any] { handler(msg) }',
        '    func respond(_ request: [String: Any], connection: Int32) -> [String: Any] {',
        '        let msg = request',
        '        let began = ProcessInfo.processInfo.systemUptime',
        tail + '    }',
        '}',
        '',
        'func serveOne(_ raw: [String: Any], live: HaejoLiveConnection, session: FakeSession, fd: Int32) -> Data? {',
        '    var msg = raw',
        switch + encode + '    return nil',
        '}',
        ''])


class _Harness:
    result = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            with tempfile.TemporaryDirectory(prefix='haejo-live-scroll-') as folder:
                folder = Path(folder)
                shutil.copy(HELPER / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                shutil.copy(FIXTURE, folder / 'main.swift')
                (folder / 'seam.swift').write_text(seam_source())
                sdk = ['-sdk', SDK] if Path(SDK).exists() else []
                built = subprocess.run([swiftc(), '-target', TARGET, *sdk, str(folder / 'LiveDirective.swift'),
                                        str(folder / 'seam.swift'), str(folder / 'main.swift'),
                                        '-o', str(folder / 'scroll')],
                                       capture_output=True, text=True, timeout=600)
                if built.returncode != 0:
                    cls.error = built.stderr[-4000:]
                    return None
                ran = subprocess.run([str(folder / 'scroll')], capture_output=True, text=True, timeout=60)
                if ran.returncode != 0:
                    cls.error = ran.stderr[-4000:]
                    return None
                cls.result = json.loads(ran.stdout)
        return cls.result


def _code(path):
    return '\n'.join(line for line in path.read_text().splitlines()
                     if not line.lstrip().startswith(('//', '///')))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


STATUSES = {
    'base': 'ready',
    # The walk and the front come first; nothing is read without them.
    'walk_incomplete': 'incomplete', 'walk_incomplete_and_not_front': 'incomplete', 'not_front': 'not_front',
    # Candidates: one main area of at least half the window, wholly inside.
    'no_scroll_area': 'none', 'minor_only': 'none', 'exact_half': 'ready', 'just_under_half': 'none',
    'two_main': 'ambiguous', 'inner_large_in_outer': 'ambiguous', 'one_main_one_sidebar': 'ready',
    'straddle': 'unreadable', 'hinted_role_mismatch': 'unreadable', 'area_frame_unreadable': 'unreadable',
    'area_owner_other': 'unreadable',
    # Its path to the pinned window.
    'path_AXPopover': 'unreadable', 'path_AXSheet': 'unreadable', 'path_AXMenu': 'unreadable',
    'path_AXDrawer': 'unreadable', 'path_scroll_ancestor': 'nested', 'path_web_ancestor': 'nested',
    'path_failed': 'unreadable', 'path_not_pinned_window': 'unreadable', 'path_cycle': 'unreadable',
    # Its one vertical bar.
    'no_bar': 'none', 'no_children': 'none', 'horizontal_only': 'none', 'two_vertical': 'unreadable',
    'orientation_unreadable': 'unreadable', 'orientation_other': 'unreadable',
    'bar_parent_other': 'unreadable', 'bar_parent_unreadable': 'unreadable', 'bar_owner_other': 'unreadable',
    'value_nan': 'unreadable', 'value_infinite': 'unreadable', 'value_above': 'unreadable',
    'value_below': 'unreadable', 'value_bool': 'unreadable', 'value_string': 'unreadable',
    'value_missing': 'unreadable', 'not_settable': 'unreadable', 'bar_frame_unreadable': 'unreadable',
    'children_unreadable': 'unreadable', 'child_role_unreadable': 'unreadable',
    # The area's own direct children: a native NSScrollView lists about fifty.
    'too_many_children': 'unreadable', 'max_children': 'ready', 'forty_one_children': 'ready',
    'native_fifty_two_children': 'ready', 'max_children_one_unreadable': 'unreadable',
    # The page, hashed only.
    'two_web_areas': 'unreadable', 'web_url_missing': 'unreadable', 'web_url_empty': 'unreadable',
    'native_no_web': 'ready',
    # What is on top at its centre (asked of the whole screen).
    'hit_other_process': 'covered', 'hit_sibling_in_window': 'covered', 'hit_other_window': 'covered',
    'hit_nothing': 'unreadable', 'hit_area_itself': 'ready', 'hit_path_unreadable': 'unreadable',
    # Time and stops win over whatever the read would have said.
    'late_before_area': 'incomplete', 'late_during_path': 'incomplete', 'late_at_hit': 'incomplete',
    'stop_during_bar': 'incomplete', 'stop_at_last_read': 'incomplete',
    # A disabled bar says settable and takes a value without moving: never used.
    'bar_disabled': 'none', 'bar_enabled_unreadable': 'unreadable', 'bar_disabled_bad_value': 'none',
    'horizontal_disabled_only': 'ready',
    # The target app's own bounded hit comes first and must show the area.
    'app_hit_missing': 'unreadable', 'app_hit_nothing': 'unreadable', 'app_hit_late': 'incomplete',
    'app_hit_other_owner': 'unreadable', 'app_hit_sibling': 'covered', 'app_hit_path_unreadable': 'unreadable',
}


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveScrollHelper(unittest.TestCase):
    def setUp(self):
        self.out = _Harness.get()
        self.assertIsNotNone(self.out, _Harness.error)

    def test_every_window_shape_gets_its_status(self):
        self.assertEqual(STATUSES, self.out['statuses'])
        self.assertEqual('unreadable', self.out['hit_unowned'])

    def test_ready_read_and_reads_skipped_when_cut_short(self):
        facts = self.out['ready_facts']
        self.assertEqual({'index': 1, 'position': 420, 'bar': 11, 'page': 'http://127.0.0.1:9123/long',
                          'area_frame': [0, 100, 800, 500], 'hits': 1}, facts)
        self.assertEqual({'incomplete': 0, 'not_front': 0, 'incomplete_lookups': 0, 'not_front_lookups': 0},
                         self.out['reads_when_cut_short'])
        # Without exactly one main area, nothing past the areas' own frames is read.
        self.assertEqual({'none': 0, 'ambiguous': 2, 'ambiguous_hits': 0}, self.out['reads_without_one_main'])

    def test_positions_targets_and_verification(self):
        self.assertEqual([0, 1000, 420, 421, 1000, 1000, -1, -1, -1], self.out['positions'])
        legal = {key for key, ok in self.out['legal'].items() if ok}
        self.assertEqual({'420>520', '420>320', '950>1000', '50>0', '420>0', '420>1000', '0>1000', '1000>0',
                          '900>1000', '100>0'}, legal)
        self.assertEqual({'exact': True, 'within': True, 'edge_above': True, 'outside': False, 'unread': False,
                          'unchanged_near': False, 'moved_near': True}, self.out['verified'])

    def test_flag_is_json_true_only(self):
        self.assertEqual({'true': True, 'json_true': True, 'false': False, 'one': False, 'json_one': False,
                          'string': False, 'nil': False}, self.out['flags'])

    def test_area_indices_are_checked_whole_before_any_lookup(self):
        checks = self.out['area_indices']
        # Sound lists: ascending, distinct, inside the count, on the wire's range.
        # Looked up for its frame, then once more for the main area's reads.
        self.assertEqual({'status': 'ready', 'lookups': 2, 'valid': '1'},
                         {k: checks['one'][k] for k in ('status', 'lookups', 'valid')})
        self.assertEqual(('ready', '17'), (checks['broad_seventeen']['status'], checks['broad_seventeen']['valid']))
        self.assertEqual(('ready', '0'), (checks['area_only_list']['status'], checks['area_only_list']['valid']))
        for name in ('empty', 'empty_list', 'count_wire_edge'):
            self.assertEqual({'status': 'none', 'lookups': 0, 'reads': 0, 'valid': ''}, checks[name], name)
        # Anything else: incomplete, with no index looked up and nothing read.
        for name in ('nil', 'duplicate', 'descending', 'negative', 'at_count', 'past_count', 'count_negative',
                     'count_short', 'more_areas_than_count', 'count_past_wire', 'index_past_wire', 'max_int',
                     'count_max_int'):
            self.assertEqual({'status': 'incomplete', 'lookups': 0, 'reads': 0, 'valid': 'nil'}, checks[name], name)

    def test_settle_after_the_reads(self):
        self.assertEqual({'ready': 'ready', 'changed_walk': 'incomplete', 'late': 'incomplete',
                          'left_front': 'not_front', 'none_left_front': 'not_front',
                          'incomplete_left_front': 'incomplete', 'covered': 'covered'}, self.out['settle'])

    def test_only_the_fixed_projection_reaches_the_ordinary_gates(self):
        self.assertEqual({'down': True, 'up': True, 'pages': False, 'left': False, 'set_value': False,
                          'vertical_name': False, 'bool_index': False}, self.out['projection'])
        self.assertEqual(['down', 'up'], self.out['ordinary_direction'])

    def test_binding_covers_area_bar_value_page_and_window(self):
        changes = self.out['binding_changes']
        self.assertFalse(changes.pop('stable'))
        self.assertFalse(changes.pop('front_not_hashed'), 'the front is rechecked, not hashed')
        self.assertTrue(all(changes.values()), changes)
        self.assertEqual({'index', 'area_frame', 'area_identity', 'bar_frame', 'bar_identity', 'position', 'page',
                          'page_to_native', 'window_frame', 'window_id', 'epoch'}, set(changes))
        self.assertTrue(self.out['binding_is_hex64'])
        self.assertTrue(self.out['kind_separated'])

    def test_ready_wire_is_exact(self):
        reply = self.out['wire_ready']
        self.assertEqual({'type', 'obs_id', 'target', 'live'}, set(reply))
        live = reply['live']
        self.assertEqual({'epoch', 'pid', 'window_id', 'window_frame', 'complete', 'items', 'scroll'}, set(live),
                         'no pointer, no other key')
        self.assertIs(False, live['complete'])
        self.assertEqual([], live['items'])
        self.assertEqual(E, live['epoch'])
        for key in ('pid', 'window_id'):
            self.assertTrue(_is_int(live[key]), key)
        self.assertTrue(all(_is_int(v) for v in live['window_frame']))
        scroll = live['scroll']
        self.assertEqual({'status', 'index', 'frame', 'position', 'binding'}, set(scroll))
        self.assertEqual('ready', scroll['status'])
        self.assertTrue(_is_int(scroll['index']) and 0 <= scroll['index'] <= 99_999)
        self.assertTrue(_is_int(scroll['position']) and 0 <= scroll['position'] <= 1000)
        self.assertEqual([0, 100, 800, 500], scroll['frame'])
        self.assertTrue(all(_is_int(v) for v in scroll['frame']))
        self.assertRegex(scroll['binding'], r'^[0-9a-f]{64}$')
        self.assertNotIn('127.0.0.1', json.dumps(reply), 'the page is hashed, never sent')
        self.assertEqual({'complete': False, 'items': 0, 'item17': False, 'ready': True}, self.out['snapshot_ready'])

    def test_refusal_wire_carries_status_only(self):
        self.assertEqual({'status': 'covered'}, self.out['wire_covered']['live']['scroll'])
        for name in ('wire_index_too_large', 'wire_frame_unusable', 'wire_ready_without_facts'):
            self.assertEqual({'status': 'unreadable'}, self.out[name]['live']['scroll'], name)
        statuses = self.out['wire_statuses']
        self.assertEqual({'none', 'ambiguous', 'nested', 'covered', 'unreadable', 'incomplete', 'not_front'},
                         set(statuses))
        for status, reply in statuses.items():
            live = reply['live']
            self.assertEqual({'status': status}, live['scroll'])
            self.assertIs(False, live['complete'])
            self.assertEqual([], live['items'])
            self.assertNotIn('pointer', live)

    def test_ordinary_snapshot_never_has_a_scroll_block(self):
        self.assertFalse(self.out['ordinary_has_scroll'])
        self.assertFalse(self.out['ordinary_wire_has_scroll'])

    def test_admission_of_flag_and_action(self):
        a = self.out['admission']
        self.assertEqual('live:scroll', a['scroll_observe'])
        self.assertEqual('yes', a['flag_stripped'])
        self.assertEqual('live', a['plain_observe'])
        for name in ('flag_false', 'flag_one', 'flag_string', 'flag_null', 'flag_list'):
            self.assertEqual('refused:live_request_invalid', a[name], name)
        for name in ('ordinary_with_flag', 'ping_with_flag', 'near_key'):
            self.assertEqual('refused:live_field_invalid', a[name], name)
        self.assertEqual('live:scrollVertical(index: 17, to: 520) | then:refused:live_act_already_used', a['act_ok'])
        self.assertEqual('live:scrollVertical(index: 17, to: 0) | then:refused:live_act_already_used', a['act_top'])
        for name in ('act_extra_key', 'act_missing_to', 'act_to_high', 'act_to_negative', 'act_to_float',
                     'act_to_bool', 'act_to_string', 'act_index_high', 'act_ordinary_scroll'):
            self.assertEqual('refused:live_action_not_allowed | then:refused:live_connection_invalidated', a[name], name)
        for name in ('act_click_deadline', 'act_expect', 'act_flag'):
            self.assertEqual('refused:live_request_invalid | then:refused:live_connection_invalidated', a[name], name)
        self.assertTrue(a['set_value_still'].startswith('live:setAmount(index: 3'))
        self.assertEqual(['scroll_vertical', 'scroll', '17'], self.out['action_names'])

    def test_a_bar_that_answers_late_is_read_again_never_written_again(self):
        lag = self.out['perform']['bar_lags']
        self.assertEqual('verified', lag['reply']['live']['outcome'])
        self.assertEqual(['RECHECK', 'HALTED', 'WRITE', 'READ', 'READ', 'READ', 'READ'], lag['events'])
        self.assertEqual([520], lag['writes'])
        self.assertEqual([0.4], lag['waits'])

    def test_one_write_then_only_reads(self):
        runs = self.out['perform']
        ok = runs['verified']
        self.assertEqual({'type': 'acted', 'action': 'scroll_vertical', 'obs_id': 's1', 'unverified': False,
                          'live': {'epoch': E, 'outcome': 'verified', 'kind': 'scroll'}}, ok['reply'])
        self.assertEqual(['RECHECK', 'HALTED', 'WRITE', 'READ'], ok['events'])
        self.assertEqual([520], ok['writes'])
        self.assertEqual([0], runs['top']['writes'])
        self.assertEqual('verified', runs['within_tolerance']['reply']['live']['outcome'])
        for name in ('outside_tolerance', 'unread', 'unchanged_at_end'):
            reply = runs[name]['reply']
            self.assertEqual({'type': 'acted', 'action': 'scroll_vertical', 'obs_id': 's1', 'unverified': True,
                              'live': {'epoch': E, 'outcome': 'dispatched', 'kind': 'scroll'}}, reply, name)
            self.assertEqual(1, len(runs[name]['writes']), name)
            self.assertEqual(5, runs[name]['reads'], name + ': read until the wait ends')
        for name, code in (('recheck_refuses', 'live_target_changed'), ('halted', 'aborted_by_user'),
                           ('illegal_target', 'live_scroll_target_invalid'),
                           ('same_target', 'live_scroll_target_invalid')):
            run = runs[name]
            self.assertEqual({'type': 'error', 'error': code, 'effect': 'not_started',
                              'live': {'epoch': E, 'outcome': 'not_started', 'kind': 'scroll'}}, run['reply'], name)
            self.assertEqual([], run['writes'], name)
            self.assertEqual(0, run['reads'], name)
        self.assertEqual([], runs['illegal_target']['events'], 'an illegal target is refused before any read')
        self.assertEqual(('not_started', 'not_started'), (runs['unsupported']['reply']['effect'],
                                                          runs['unsupported']['reply']['live']['outcome']))
        self.assertEqual(('unknown', 'unknown'), (runs['cannot_complete']['reply']['effect'],
                                                  runs['cannot_complete']['reply']['live']['outcome']))
        for name in ('unsupported', 'cannot_complete'):
            self.assertEqual(0, runs[name]['reads'], 'no read back and no retry after a failed write')
        self.assertEqual('live_action_not_allowed', runs['not_a_scroll']['reply']['error'])
        self.assertEqual([], runs['not_a_scroll']['writes'])
        self.assertEqual({'error': 'live_action_not_allowed', 'writes': 0, 'presses': 0}, self.out['r2_dispatch'])

    def test_serve_seam_keeps_a_slow_scroll_act_exact(self):
        """Real serve switch + session timing tail + encoding, scripted handle only."""
        seam = self.out['seam']
        five = ['action', 'live', 'obs_id', 'type', 'unverified']
        for name, outcome, unverified in (('scroll_verified_slow', 'verified', False),
                                          ('scroll_unverified_slow', 'dispatched', True),
                                          ('scroll_verified_fast', 'verified', False)):
            act = seam[name]['act']
            self.assertEqual(five, sorted(act), name)
            self.assertIs(unverified, act['unverified'], name)
            self.assertEqual({'epoch': E, 'outcome': outcome, 'kind': 'scroll'}, act['live'], name)
            self.assertEqual(['live', 'live'], seam[name]['routes'], name)
        # Any other extra key still reaches the launcher, which refuses it.
        self.assertEqual(sorted(five + ['extra']), sorted(seam['scroll_extra_slow']['act']))
        nested = seam['scroll_nested_slow']['act']
        self.assertEqual(five, sorted(nested))
        self.assertIn('coordination_elapsed_ms', nested['live'], 'only the top-level session key is taken off')
        # A scroll act's error: timing key off, the stop's source still named.
        error = seam['scroll_error_slow']['act']
        self.assertEqual({'type': 'error', 'error': 'aborted_by_user', 'effect': 'not_started', 'abort_source': 'menu',
                          'live': {'epoch': E, 'outcome': 'not_started', 'kind': 'scroll'}}, error)

    def test_serve_seam_leaves_every_other_reply_as_it_was(self):
        seam = self.out['seam']
        # The session still times them (the delay is real and bounded).
        observed = seam['scroll_observe_slow']['observe']
        self.assertGreater(observed.pop('coordination_elapsed_ms'), 20)
        self.assertEqual({'type', 'obs_id', 'target', 'live'}, set(observed))
        amount = seam['amount_slow']
        self.assertGreater(amount['act']['coordination_elapsed_ms'], 20)
        self.assertEqual('set_amount', amount['act']['live']['kind'])
        self.assertEqual(['live', 'live'], amount['routes'])
        ordinary = seam['ordinary_slow']
        self.assertGreater(ordinary['act']['coordination_elapsed_ms'], 20)
        self.assertEqual(['ordinary'], ordinary['routes'])
        refused = seam['refused']
        self.assertEqual({'type': 'error', 'error': 'live_action_not_allowed', 'effect': 'not_started'}, refused['act'])
        self.assertEqual(['live'], refused['routes'], 'a refused act never reaches the session')
        self.assertEqual({'scroll': ['other', 'type'], 'amount': ['coordination_elapsed_ms', 'other', 'type'],
                          'observe': ['coordination_elapsed_ms', 'other', 'type']}, self.out['wire_reply'])

    def test_recheck_rebinds_the_same_bar_only(self):
        self.assertEqual({'unchanged': 'ok:bar11', 'person_scrolled': 'live_target_changed',
                          'page_navigated': 'live_target_changed:bar11', 'area_moved': 'live_target_changed:bar11',
                          'bar_replaced': 'live_target_changed:bar17', 'popover_now_covers': 'live_target_changed',
                          'panel_now_covers': 'live_target_changed', 'stopped': 'aborted_by_user',
                          'bar_disabled_before_write': 'live_target_changed',
                          'bar_enabled_unread_before_write': 'live_target_changed',
                          'app_hit_busy_before_write': 'live_target_changed',
                          'app_hit_gone_before_write': 'live_target_changed'},
                         self.out['recheck'])

    def test_disabled_bar_is_never_used_or_verified(self):
        self.assertEqual({'enabled': 520, 'disabled': -1, 'enabled_unread': -1, 'other_parent': -1},
                         self.out['read_back'])
        self.assertEqual({'true': 'true', 'false': 'false', 'one': 'nil', 'string': 'nil', 'nil': 'nil'},
                         self.out['booleans'])
        runs = self.out['perform']
        self.assertEqual('verified', runs['enabled_after_write']['reply']['live']['outcome'])
        for name in ('disabled_after_write', 'enabled_unread_after_write'):
            reply = runs[name]['reply']
            self.assertEqual({'type': 'acted', 'action': 'scroll_vertical', 'obs_id': 's1', 'unverified': True,
                              'live': {'epoch': E, 'outcome': 'dispatched', 'kind': 'scroll'}}, reply, name)
            self.assertEqual([520], runs[name]['writes'], name)
            self.assertEqual(5, runs[name]['reads'], name + ': read until the wait ends')

    def test_app_hit_comes_first_and_system_hit_stays_mandatory(self):
        order = self.out['hit_order']
        self.assertEqual({'status': 'ready', 'app_hits': 1, 'system_hits': 1}, order['base'])
        for name, status in (('app_missing', 'unreadable'), ('app_nothing', 'unreadable'), ('app_late', 'incomplete'),
                             ('app_other_owner', 'unreadable'), ('app_sibling', 'covered')):
            self.assertEqual(status, order[name]['status'], name)
            self.assertEqual(0, order[name]['system_hits'], name + ': no whole-screen ask after the app refused')
        self.assertEqual(0, order['app_missing']['app_hits'])
        self.assertEqual({'status': 'covered', 'app_hits': 1, 'system_hits': 1}, order['app_shown_system_other'])
        self.assertEqual({'status': 'none', 'app_hits': 0, 'system_hits': 0}, order['disabled'])

    def test_window_list_is_judged_before_the_whole_screen_hit(self):
        order = self.out['windows_order']
        core = [376, 326, 48, 48]
        clear = {'status': 'ready', 'app_hits': 1, 'windows': 1, 'system_hits': 1, 'area': core}
        # Uncovered: one list verdict over the centre square, then the whole-screen hit.
        for name in ('uncovered', 'touching_square_edge', 'elsewhere', 'two_windows_clear', 'behind_pinned'):
            self.assertEqual(clear, order[name], name)
        # Covered (another app above that lets clicks through, a 1 pt sliver
        # over the square that misses its centre, one of two windows, Haejo's
        # own panel, the app's own other window): covered, no whole-screen hit.
        for name in ('above_click', 'sliver_over_square_not_centre', 'two_windows_one_over', 'haejo_panel_over',
                     'same_app_window_over'):
            self.assertEqual({'status': 'covered', 'app_hits': 1, 'windows': 1, 'system_hits': 0, 'area': core},
                             order[name], name)
        # The recheck before the write asks it too.
        self.assertEqual('covered', order['above_click_recheck']['status'])
        self.assertEqual(0, order['above_click_recheck']['system_hits'])
        # No list, or the pinned window not in it as the pinned app's: unreadable.
        for name in ('no_list', 'pinned_missing', 'pinned_other_owner'):
            self.assertEqual({'status': 'unreadable', 'app_hits': 1, 'windows': 1, 'system_hits': 0, 'area': core},
                             order[name], name)
        # Out of time or stopped at the list, or before it: incomplete, never the whole-screen hit.
        for name in ('late', 'stop_at_list'):
            self.assertEqual({'status': 'incomplete', 'app_hits': 1, 'windows': 1, 'system_hits': 0, 'area': core},
                             order[name], name)
        for name in ('stop_before_list', 'late_before_list'):
            self.assertEqual({'status': 'incomplete', 'app_hits': 1, 'windows': 0, 'system_hits': 0}, order[name], name)
        # After the app's own hit, never before it.
        self.assertEqual({'status': 'unreadable', 'app_hits': 1, 'windows': 0, 'system_hits': 0}, order['app_nothing'])
        # A synthetic reader without a list judges none; the AX reader always has one (wiring test).
        self.assertEqual({'status': 'ready', 'app_hits': 1, 'windows': 0, 'system_hits': 1},
                         order['synthetic_without_list'])


def _glue(source):
    return source[source.index('func liveWindowFrame('):source.index('struct DocumentSelectionProblem')]


def _body(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


class LiveScrollHelperWiring(unittest.TestCase):
    def setUp(self):
        self.source = _code(HELPER / 'HaejoHelper.swift')
        self.glue = _glue(self.source)
        self.directive = _code(HELPER / 'LiveDirective.swift')

    def test_serve_assembly_strips_timing_on_the_live_case_only(self):
        switch, abort, tail = seam_parts()
        self.assertIn('if ms>20 { reply["coordination_elapsed_ms"]=ms }', tail)
        self.assertIn('static let coordinationKey = "coordination_elapsed_ms"', self.directive)
        live_case = switch[switch.index('case .live(let request):'):switch.index('case .ordinary:')]
        self.assertIn('reply = HaejoLiveScroll.wireReply(HaejoLiveInFlight.shared.serving(context) '
                      '{ session.respond(msg,connection:fd) },\n', live_case)
        self.assertIn('request: request)', live_case)
        for other in (switch[switch.index('case .refused'):switch.index('case .live')],
                      switch[switch.index('case .ordinary:'):]):
            self.assertNotIn('wireReply', other)
        self.assertEqual(1, self.source.count('HaejoLiveScroll.wireReply('))
        # Keyed on the typed request only, removing that one key and nothing else.
        wire = _body(self.directive, 'static func wireReply(', '\n    }\n')
        self.assertIn('guard case .scrollVertical? = request.action, reply[coordinationKey] != nil else { return reply }',
                      wire)
        self.assertEqual(1, wire.count('removeValue('))
        self.assertIn('out.removeValue(forKey: coordinationKey)', wire)

    def test_capability_is_announced_next_to_live(self):
        caps = _body((HELPER / 'HaejoHelper.swift').read_text(), 'let helperCapabilities: [String] = [',
                     '] + experimentalForegroundCapabilities')
        self.assertIn('"live.v1"', caps)
        self.assertIn('"live.scroll_v1"', caps)
        self.assertIn('static let capability = "live.scroll_v1"', self.directive)

    def test_only_the_private_observe_takes_the_scroll_path(self):
        observe = _body(self.glue, 'func liveObserve(', 'func liveFocusQuietly(')
        branch = observe.index('if request.scroll {')
        self.assertLess(observe.index('guard connection.pin(start: scope.start)'), branch)
        # Its own structural walk: before the ordinary strict walk, item facts,
        # occlusion pass or pointer read, and it never falls through to them.
        for later in ('observe(target, requireWindow: true, strictTraversal: true)', 'let frontBefore',
                      'for (index, element) in latestElements.enumerated()',
                      'HaejoLiveOcclusion.observe(', 'HaejoLivePointer.sample('):
            self.assertLess(branch, observe.index(later), later)
        scroll = observe[branch:observe.index('guard ensureVisibleControl(', branch)]
        self.assertIn('switch liveScrollSnapshot(target: target, scope: scope, epoch: request.epoch, connection: connection) {', scroll)
        self.assertIn('case .refused(let code): return HaejoLive.refusal(code)', scroll)
        self.assertIn('connection.snapshot = snapshot\n            return snapshot.reply(target: target)', scroll)
        self.assertEqual(2, scroll.count('return '), 'both cases return')
        for banned in ('reply[', 'latestElements', 'strictTraversal', 'tree'):
            self.assertNotIn(banned, scroll, banned)
        self.assertEqual(1, self.source.count('liveScrollSnapshot(') - 1, 'one call and its definition')
        # Nothing but the admitted request decides it: the flag is never read from the message here.
        self.assertNotIn('"live_scroll"', self.glue)
        self.assertNotIn('flagKey', self.glue)
        self.assertEqual(1, self.source.count('request.scroll'))

    def test_scroll_observation_is_bounded_and_rechecks_the_walk(self):
        body = _body(self.glue, 'func liveScrollSnapshot(', 'func liveScrollAct(')
        self.assertIn('let deadline = clock() + HaejoLive.readSeconds', body)
        self.assertIn('reader: HaejoLiveScrollAX.reader(pid: scope.pid, window: scope.window, windowID: scope.id,\n'
                      '                                                                        '
                      'rows: { liveCoverRows(scope.id) }), now: clock,', body)
        # The pinned window's number is checked against the scope before any read.
        self.assertLess(body.index('nativeWindowID(scope.window) == scope.id'),
                        body.index('HaejoLiveScrollAX.reader('))
        self.assertIn('stopped: liveReadStopped', body)
        for needed in ('latestObsID == obsID', 'nativeProcessStartIdentity(scope.pid) == scope.start',
                       'nativeWindowID(scope.window) == scope.id', 'frontAfter == frontPID',
                       'liveWindowOnScreen(scope.pid, scope.id)', 'HaejoLiveGuard.window(scope.window',
                       'inTime: clock() <= deadline && !liveReadStopped()'):
            self.assertIn(needed, body, needed)
        for banned in ('HaejoLiveReader.facts(', 'HaejoLivePointer.sample(', 'HaejoLiveOcclusion',
                       'HaejoLiveSnapshotBuilder', 'attr(', 'observe(target', 'strictTraversal', 'walk(',
                       'reply["tree"]', 'hintedAreas', 'AXUIElementSetMessagingTimeout', 'AXUIElementCreateSystemWide',
                       'NSLog', 'print(', 'note('):
            self.assertNotIn(banned, body, banned)

    def test_scroll_observation_walks_the_pinned_window_structurally(self):
        body = _body(self.glue, 'func liveScrollSnapshot(', 'func liveScrollAct(')
        order = [
            # Nothing earlier stays usable, before any check or read.
            'liveScrollPublish(pid: -1, start: nil, target: "", elements: [])',
            'guard nativeProcessStartIdentity(scope.pid) == scope.start, nativeWindowID(scope.window) == scope.id else {',
            'if abortState.isStopped { return .refused("aborted_by_user") }',
            'guard ensureVisibleControl(forPID: scope.pid, windowless: true) else {',
            'let pageReady = livePageReady(scope, connection)',
            'guard let frame = liveWindowFrame(scope.window)',
            'let frontPID = nativeFrontmostProcessPID() ?? 0',
            'let structure = HaejoLiveScroll.collect(window: scope.window, pid: scope.pid,',
            'let walked = pageReady && structure.outcome == .complete',
            'let usable = walked && stillPinned',
            '? liveScrollPublish(pid: scope.pid, start: scope.start, target: target, elements: structure.areas)',
            ': liveScrollPublish(pid: -1, start: nil, target: "", elements: [])',
            'let deadline = clock() + HaejoLive.readSeconds',
            'let read = HaejoLiveScroll.observe(areas: usable ? Array(published.indices) : nil,',
            'let frontAfter = nativeFrontmostProcessPID() ?? 0',
            'let status = HaejoLiveScroll.settle(']
        positions = [body.index(marker) for marker in order]
        self.assertEqual(sorted(positions), positions)
        self.assertIn('reader: HaejoLiveScrollAX.structureReader, now: clock,', body)
        self.assertIn('deadline: clock() + HaejoLiveScroll.structureSeconds,', body)
        # The walk, the area's reads and the window's place: each stops on the same signal.
        self.assertEqual(3, body.count('stopped: liveReadStopped'))
        self.assertIn('$0.pid == scope.pid && $0.id == scope.id && $0.start == scope.start && CFEqual($0.window, scope.window)',
                      body)
        self.assertIn('count: published.count, foreground: inFront, node: { published[$0] },', body)
        # The publish writes the shared observation whole, and nothing else does on this path.
        publish = _body(self.glue, 'func liveScrollPublish(', '\n}\n')
        for line in ('let obsID = "s" + UUID().uuidString.prefix(8)', 'latestObsID = obsID', 'latestElements = elements',
                     'latestTargetPID = pid', 'latestProcessStart = start', 'latestTargetName = target',
                     'latestDocumentToken = nil', 'latestContinuation = nil'):
            self.assertIn(line, publish, line)
        for name in ('latestObsID = ', 'latestElements = ', 'latestTargetPID = ', 'latestElements.append',
                     'latestElements[', 'latestProcessStart = '):
            self.assertNotIn(name, body, name)
        self.assertEqual(3, body.count('liveScrollPublish('))
        # The only caller of the structural walk and its reader.
        self.assertEqual(1, self.source.count('HaejoLiveScroll.collect('))
        self.assertEqual(1, self.source.count('HaejoLiveScrollAX.structureReader'))
        self.assertEqual(2, self.source.count('liveScrollPublish(pid: -1, start: nil, target: "", elements: [])'))
        self.assertEqual(4, self.source.count('liveScrollPublish('), 'three calls and the definition')

    def test_structural_walk_reads_role_and_children_only(self):
        scroll = self.directive[self.directive.index('enum HaejoLiveScroll {'):]
        self.assertNotIn('hintedAreas', self.directive)
        self.assertNotIn('tree:', _body(scroll, 'static func observe<Node>(', 'static func settle('))
        self.assertIn('static func observe<Node>(areas: [Int]?, count: Int, foreground: Bool,', scroll)
        self.assertIn('guard let hints = validAreas(areas, count: count) else { return Read(status: .incomplete) }', scroll)
        for limit in ('static let structureSeconds: Double = 2', 'static let structureNodes = 40_000',
                      'static let structureDepth = 160', 'static let structureChildren = 4_000',
                      'static let structureAreas = 512', 'static let structureCountAt = 256',
                      'static let maxChildren = 160'):
            self.assertIn(limit, scroll, limit)
        ax = scroll[scroll.index('enum HaejoLiveScrollAX'):]
        read = _body(ax, 'static func structureRead(', 'static func structureChildren(')
        self.assertIn('HaejoLiveReader.bounded(element, timeout: timeout) {', read)
        self.assertIn('batch(element, ["AXRole", "AXChildren"])', read)
        self.assertEqual(1, read.count('batch('))
        children = _body(ax, 'static func structureChildren(', 'static func structureCount(')
        self.assertIn('error == .attributeUnsupported || error == .noValue else { return .failed }', children)
        count = _body(ax, 'static func structureCount(', 'static var structureReader:')
        self.assertIn('HaejoLiveReader.bounded(element, timeout: timeout) {', count)
        self.assertIn('AXUIElementGetAttributeValueCount(element, "AXChildren" as CFString, &count) == .success', count)
        reader = _body(ax, 'static var structureReader:', 'static func readBack(')
        self.assertIn('owner: { HaejoLivePointer.owner($0) },', reader)
        self.assertIn('same: { CFEqual($0, $1) })', reader)
        structural = read + children + count + reader
        for banned in ('AXTitle', 'AXValue"', 'AXDescription', 'AXURL', 'AXDocument', 'AXPosition', 'AXSize',
                       'AXIdentifier', 'AXDOMIdentifier', 'AXActions', 'AXParent', 'CopyElementAtPosition',
                       'AXUIElementCopyAttributeValues(', 'SetAttributeValue', 'PerformAction'):
            self.assertNotIn(banned, structural, banned)
        collect = _body(scroll, 'static func collect<Node>(', '    enum Fit')
        for needed in ('guard reader.owner(node) == pid else { return end(.unreadable("process")) }',
                       'guard role == "AXWindow" else { return end(.unreadable("root")) }',
                       'case .failed: return end(.unreadable("children"))',
                       'guard counted == kids.count else { return end(.unreadable("count")) }',
                       'for kid in kids.reversed() where seen.insert(kid) {',
                       'else { return end(.unreadable("changed")) }'):
            self.assertIn(needed, collect, needed)
        for banned in ('print(', 'NSLog', 'note(', 'Logger', 'FileHandle', 'URLSession'):
            self.assertNotIn(banned, collect, banned)

    def test_scroll_act_branch_and_its_single_write(self):
        act_fn = _body(self.glue, 'func liveAct(', 'func liveScrollSnapshot(')
        first = act_fn[act_fn.index('{') + 1:].lstrip().splitlines()[0]
        self.assertEqual('if case .scrollVertical? = request.action { return liveScrollAct(msg, connection, request) }',
                         first.strip())
        body = self.glue[self.glue.index('func liveScrollAct('):]
        order = ['snapshot.epoch == request.epoch', 'guard !snapshot.complete, snapshot.items.isEmpty',
                 'block.binding == binding', 'msg["click_deadline_uptime"] == nil, msg["expect"] == nil',
                 'HaejoLiveScroll.legal(from: seen.position, to: to)', 'func recheck()',
                 'if let problem = recheck() { return refused(problem) }',
                 'return act(obsID, target, HaejoLiveScroll.ordinary(index: index, from: seen.position, to: to),',
                 'HaejoLiveScroll.perform(action, from: seen.position']
        positions = [body.index(marker) for marker in order]
        self.assertEqual(sorted(positions), positions)
        self.assertEqual(1, body.count('AXUIElementSetAttributeValue('))
        self.assertIn('AXUIElementSetAttributeValue(bar, kAXValueAttribute as CFString,', body)
        self.assertIn('guard let bar = freshBar else { return .actionUnsupported }', body)
        self.assertIn('freshBar = fresh == binding ? bar : nil', body)
        self.assertIn('let deadline = clock() + HaejoLive.recheckSeconds', body)
        self.assertIn('guard now.foreground, now.onScreen else { return nil }', body)
        self.assertIn('foreground: { liveForeground(snapshot.scope.pid, pinnedWindow)\n'
                      '            && HaejoLiveCover.clear(windowID: snapshot.scope.windowID, pid: snapshot.scope.pid, areas: coverCore,\n'
                      '                                    list: { liveCoverRows(snapshot.scope.windowID) }, stopped: liveReadStopped) },', body)
        self.assertIn('click: nil)', body)
        # The recheck's examine judges the same window list of the pinned window, then the screen hit.
        self.assertIn('reader: HaejoLiveScrollAX.reader(pid: now.pid, window: pinnedWindow,\n'
                      '                                                                                '
                      'windowID: now.windowID,\n'
                      '                                                                                '
                      'rows: { liveCoverRows(now.windowID) }),', body)
        for banned in ('AXUIElementPerformAction', 'CGEvent', '.post(', 'postToPid', 'scrollWheel', 'keyCode',
                       'AXUIElementCopyElementAtPosition', 'elementAtPoint(', 'scrollBar(near:', 'while ', 'repeat {',
                       'NSLog', 'print(', 'note('):
            self.assertNotIn(banned, body, banned)
        # The R2 glue keeps its own single amount write and press.
        self.assertEqual(1, self.glue.count('AXUIElementSetAttributeValue(element, kAXValueAttribute'))
        self.assertEqual(1, self.glue.count('AXUIElementPerformAction(element, kAXPressAction'))

    def test_act_lets_only_the_fixed_projection_through_live_dispatch(self):
        body = _body(self.source, 'func act(_ obsID: String', '    switch name {\n    case "window_input":')
        gate = body[body.index('if let liveDispatch'):body.index('return liveDispatch(element(), p)')]
        self.assertIn('["set_value", "click"].contains(name) || HaejoLiveScroll.isOrdinaryProjection(action)', gate)
        self.assertEqual(1, self.source.count('liveDispatch(element(), p)'))
        projection = _body(self.directive, 'static func isOrdinaryProjection(', 'struct IO {')
        self.assertIn('Set(action.keys) == ["name", "element_index", "direction"]', projection)
        self.assertIn('direction == "up" || direction == "down"', projection)

    def test_scroll_source_only_reads_and_writes_once(self):
        scroll = self.directive[self.directive.index('enum HaejoLiveScroll {'):]
        for banned in ('AXUIElementSetAttributeValue', 'AXUIElementPerformAction', 'AXUIElementSetMessagingTimeout',
                       'CGEvent', '.post(', 'activate(', 'kAXFocusedAttribute', 'print(', 'NSLog', 'Logger',
                       'FileHandle', 'AXUIElementCreateApplication'):
            self.assertNotIn(banned, scroll, banned)
        perform = _body(scroll, 'static func perform(', '\n}\n')
        self.assertEqual(1, perform.count('io.write('))
        self.assertEqual(1, perform.count('io.read()'))
        for loop in ('while', 'for ', 'repeat'):
            self.assertNotIn(loop, perform, loop)
        # The one bounded wait only reads, after the one write.
        wait = 'io.settle(readBackSeconds) { verified(from: from, to: to, after: io.read()) }'
        self.assertEqual((1, 1), (perform.count('settle('), perform.count(wait)))
        self.assertLess(perform.index('io.write('), perform.index(wait))
        self.assertLess(perform.index('legal(from: from, to: to)'), perform.index('io.recheck()'))
        self.assertLess(perform.index('io.recheck()'), perform.index('io.halted()'))
        self.assertLess(perform.index('io.halted()'), perform.index('io.write('))
        # Every scroll AX read goes through the bounded reader.
        ax = scroll[scroll.index('enum HaejoLiveScrollAX'):]
        for name in ('static func area(', 'static func children(', 'static func bar(', 'static func readBack(',
                     'static func wrapperRead(', 'static func clipFrame('):
            fn = ax[ax.index(name):]
            fn = fn[:fn.index('\n    }\n') if '\n    }\n' in fn else len(fn)]
            self.assertIn('HaejoLiveReader.bounded(', fn, name)
        self.assertIn('HaejoLiveScroll.maxChildren + 1', ax)
        # AXEnabled is read with the bar and again at the read back, as a boolean only.
        bar = ax[ax.index('static func bar('):ax.index('static func readBack(')]
        self.assertIn('["AXOrientation", "AXValue", "AXPosition", "AXSize", "AXEnabled"]', bar)
        self.assertIn('read.enabled = HaejoLiveScroll.boolean(values[4])', bar)
        back = ax[ax.index('static func readBack('):ax.index('static func reader(')]
        self.assertIn('["AXParent", "AXValue", "AXEnabled"]', back)
        self.assertIn('HaejoLiveScroll.readBackPosition(', back)
        self.assertNotIn('enabled = true', scroll, 'no default-true path')
        self.assertIn('var enabled: Bool? = nil', scroll)
        self.assertIn('var appHit: ((CGPoint, Float) -> Node?)? = nil', scroll)
        # The app's own hit is R2's bounded probe; the system-wide hit gets no timeout at all.
        reader = ax[ax.index('static func reader(pid: pid_t, window: AXUIElement, windowID: CGWindowID,\n'
                             '                       rows: @escaping () -> [[String: Any]]?)'):]
        self.assertIn('let probe = HaejoLiveReader.hitProbe(pid: pid, window: window)', reader)
        self.assertIn('appHit: probe.hit,', reader)
        # The real list, always: the same verdict as the act's guard, never a nil or a default.
        # Followed directly by the inner clipping frame, bound to the bounded AX frame read
        # (as the next initializer argument, or set on the built reader before it is returned).
        # The list itself is passed, so a passive Dock confirmation reads it again fresh.
        windows_call = 'windows: { HaejoLiveCover.verdict(list: rows, windowID: windowID, pid: pid, areas: [$0]) }'
        self.assertNotIn('HaejoLiveCover.verdict(rows:', ax, 'no stale rows confirmation in the helper reader')
        as_argument = windows_call + ',\n            clipFrame: { clipFrame($0, timeout: $1) })'
        as_property = (windows_call + ')\n'
                       '        // Page geometry for the inner clipping check, always set, read fresh.\n'
                       '        scroll.clipFrame = { clipFrame($0, timeout: $1) }\n'
                       '        return scroll\n')
        reader = reader[:reader.index('\n    }\n')]
        self.assertEqual(1, ax.count(windows_call))
        self.assertEqual(1, reader.count(as_argument) + reader.count(as_property))
        self.assertEqual(1, ax.count('windows:'))
        self.assertEqual(1, ax.count('clipFrame: {') + ax.count('.clipFrame = {'))
        self.assertEqual(1, ax.count('{ clipFrame($0, timeout: $1) }'))
        self.assertIn('var clipFrame: ((Node, Float) -> CGRect?)? = nil', scroll)
        # The clipping frame reads only position and size; the wrapper read only its fixed batch.
        clip = ax[ax.index('static func clipFrame('):]
        clip = clip[:clip.index('\n    }\n')]
        self.assertIn('batch(element, ["AXPosition", "AXSize"])', clip)
        self.assertIn('read: { wrapperRead($0, timeout: $1) })', ax)
        wrap = ax[ax.index('static func wrapperRead('):]
        wrap = wrap[:wrap.index('\n    }\n')]
        self.assertIn('["AXRole", "AXParent", "AXWindow", "AXTopLevelUIElement",', wrap)
        for banned in ('AXTitle', 'AXValue', 'AXURL', 'AXDescription', 'AXIdentifier'):
            self.assertNotIn(banned, clip, banned)
            self.assertNotIn(banned, wrap, banned)
        self.assertIn('var windows: ((CGRect) -> HaejoLiveCover.Verdict)? = nil', scroll)
        self.assertIn('hit: { point, _ in HaejoLivePointer.systemHit(point) },', reader)
        for banned in ('AXUIElementCreateSystemWide', 'SetMessagingTimeout'):
            self.assertNotIn(banned, scroll, banned)
        examine = _body(scroll, 'static func examine<Node>(', 'static func observe<Node>(')
        self.assertLess(examine.index('let mine = appHit(point, appTime)'), examine.index('let found = reader.hit(point, hitTime)'))
        self.assertIn('guard let appHit = reader.appHit else { return unreadable }', examine)
        # The window list after the app's own hit and before the whole-screen hit,
        # its square the act's own, bounded and stop-checked on both sides.
        windows = examine[examine.index('if let windows = reader.windows {'):examine.index('let found = reader.hit(point, hitTime)')]
        self.assertLess(examine.index('let mine = appHit(point, appTime)'), examine.index('if let windows = reader.windows {'))
        for needed in ('guard let core = HaejoLiveCover.core(of: areaFrame) else { return unreadable }',
                       'guard budget() != nil else { return incomplete }', 'let verdict = windows(core)',
                       'if late() { return incomplete }', 'case .clear: break',
                       'case .covered: return Read(status: .covered)', 'case .unknown: return unreadable'):
            self.assertIn(needed, windows, needed)
        self.assertLess(windows.index('guard budget() != nil'), windows.index('let verdict = windows(core)'))
        self.assertLess(windows.index('let verdict = windows(core)'), windows.index('if late() { return incomplete }'))
        self.assertLess(examine.index('guard enabled else { return Read(status: .none) }'),
                        examine.index('let mine = appHit(point, appTime)'))

    def test_wire_and_binding_carry_no_screen_text(self):
        wire = _body(self.directive, 'static func wire(_ snapshot: HaejoLiveSnapshot', 'static func ordinary(')
        for banned in ('label', 'identifier', 'page', 'title', 'pointer', 'value'):
            self.assertNotIn(banned, wire, banned)
        self.assertIn('"complete": false', wire)
        snapshot = _body(self.directive, 'struct HaejoLiveSnapshot', 'enum HaejoLiveBinding')
        self.assertIn('if let scroll { return HaejoLiveScroll.wire(self, block: scroll, windowFrame: windowFrame) }',
                      snapshot)

    def test_admission_strips_the_flag_before_ordinary_handling(self):
        admit = _body(self.directive, 'func admit(_ msg: inout [String: Any]) -> Admission {', 'final class HaejoLiveContext')
        strip = admit.index('let rawScroll = msg.removeValue(forKey: HaejoLiveScroll.flagKey)')
        self.assertLess(strip, admit.index('guard carriesLive else {\n            if !bound'))
        self.assertLess(strip, admit.index('guard Set(msg.keys).isSubset(of: allowed)'))
        self.assertLess(admit.index('if invalidated { return .refused("live_connection_invalidated") }'),
                        admit.index('if rawScroll != nil {'))
        self.assertIn('guard kind == "observe", HaejoLiveScroll.flag(rawScroll) else { return fail("live_request_invalid") }',
                      admit)
        self.assertIn('if case .scrollVertical = action, msg["click_deadline_uptime"] != nil || msg["expect"] != nil {',
                      admit)
        # The flag is no ordinary live field: never in the keys a request may keep.
        keys = _body(self.directive, 'enum HaejoLive {', 'static func isDigit')
        self.assertNotIn('live_scroll', keys)


if __name__ == '__main__':
    unittest.main()
