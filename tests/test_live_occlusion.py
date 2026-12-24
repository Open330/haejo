"""Haejo Live: a target something covers or clips is never bound, located or acted on.

helper/LiveDirective.swift asks the target app's own hit test
(AXUIElementCopyElementAtPosition on the application element) what it shows at
sample points of each would-be target, and follows parents from the answer
upward: only the target itself or something inside it counts. The real
HaejoLiveHit, HaejoLiveOcclusion, HaejoLiveSnapshotBuilder, HaejoLiveGuard and
HaejoLiveDispatch are compiled with tests/fixtures/live_occlusion.swift in a
temporary directory and run against a made-up app (integer nodes, a parent
map and a front-to-back stack of rectangles, a fake clock and stop). The wires
they build are then read by the real live_screen selector. Nothing here
touches AX, an app, the screen, input or the microphone.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from haejo import live_screen as ls

ROOT = Path(__file__).resolve().parents[1]
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'
ROWS = [20, 21, 22, 23, 24, 25]          # trip, food, books: amount then submit
CANDIDATE_POINTS = 9                     # centre, four edge middles, four corners


@dataclass(frozen=True)
class Ask:
    kind: str
    query: str = ''
    row: int | None = None
    amount: int | None = None
    corrected: bool = False
    relative: bool = False
    submit_forbidden: bool = False
    deictic: bool = False
    spoken: str = ''


def locate(name):
    return Ask('locate', query=name, spoken=name)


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
            sdk = ['-sdk', SDK] if Path(SDK).exists() else []
            with tempfile.TemporaryDirectory(prefix='haejo-live-occlusion-') as folder:
                folder = Path(folder)
                shutil.copy(ROOT / 'helper' / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                shutil.copy(ROOT / 'tests' / 'fixtures' / 'live_occlusion.swift', folder / 'main.swift')
                built = subprocess.run([swiftc(), '-target', TARGET, *sdk, str(folder / 'LiveDirective.swift'),
                                        str(folder / 'main.swift'), '-o', str(folder / 'harness')],
                                       capture_output=True, text=True, timeout=300)
                if built.returncode != 0:
                    cls.error = built.stderr[-4000:]
                    return None
                ran = subprocess.run([str(folder / 'harness')], capture_output=True, text=True, timeout=60)
                if ran.returncode != 0:
                    cls.error = ran.stderr[-4000:]
                    return None
                cls.result = json.loads(ran.stdout)
        return cls.result


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = _Harness.get()
        if result is None:
            raise AssertionError('occlusion harness failed: ' + str(_Harness.error))
        cls.r = result


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class SamplePointTests(_Base):
    def rounded(self, points):
        return [[round(x, 6), round(y, 6)] for x, y in points]

    def test_centre_then_edge_middles_then_corners_moved_inward(self):
        p = self.r['points']
        self.assertEqual(CANDIDATE_POINTS, p['full_points'])
        # 160x30 field: edge middles 1.1 inside, corners 2.25 inside both edges.
        self.assertEqual([[180, 265], [180, 251.1], [258.9, 265], [180, 278.9], [101.1, 265],
                          [102.25, 252.25], [257.75, 252.25], [257.75, 277.75], [102.25, 277.75]],
                         self.rounded(p['field']))
        self.assertEqual([[180, 265]], p['centre_only'], 'ordinary lookups ask the centre only')

    def test_a_tiny_control_keeps_nine_distinct_points_inside_it(self):
        # 4x4: every inset capped at a quarter of the side (1 point).
        self.assertEqual([[12, 12], [12, 11], [13, 12], [12, 13], [11, 12], [11, 11], [13, 11], [13, 13], [11, 13]],
                         self.rounded(self.r['points']['tiny']))
        self.assertEqual(dict.fromkeys(('pill', 'circle', 'four', 'wide', 'tall', 'field'), True),
                         self.r['points']['distinct_inside'])

    def test_rounded_controls_centre_and_edges_inside_corners_only_up_to_a_radius(self):
        self.assertEqual(dict.fromkeys(('pill', 'circle', 'four', 'wide', 'tall', 'field'), True),
                         self.r['points']['edges_in_ellipse'])
        # Corners 2.25 inside stay in a corner rounded up to about 7.7 points.
        # Past that a corner point lies outside: such a control is refused, never passed.
        self.assertEqual({'field_r6': True, 'button_r6': True, 'field_r7_5': True, 'field_r8': False,
                          'field_r10': False, 'pill': False, 'circle': False},
                         self.r['points']['rounded_all_inside'])

    def test_only_the_part_that_can_show_is_sampled(self):
        p = self.r['points']
        for point in p['clipped_by_view']:
            self.assertGreaterEqual(point[1], 100, 'never above the page scroll area')
        for key in ('unknown_view', 'sliver', 'outside', 'no_frame', 'nan'):
            self.assertEqual([], p[key], key)


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class JudgeTests(_Base):
    def verdict(self, key):
        return self.r['judge'][key]['verdict']

    def test_the_target_or_something_inside_it_shows_it(self):
        for key in ('self', 'child_text', 'grandchild'):
            self.assertEqual('shown', self.verdict(key), key)
            self.assertEqual(CANDIDATE_POINTS, self.r['judge'][key]['hits'], key)

    def test_anything_else_of_the_app_or_another_process_covers_it(self):
        for key in ('sibling_header', 'edge_overlay_right', 'edge_overlay_bottom', 'ancestor_answers',
                    'other_window', 'other_process'):
            self.assertEqual('covered', self.verdict(key), key)
        # One covered edge decides at that point; later points are not asked.
        self.assertEqual(2, self.r['judge']['sibling_header']['hits'])
        self.assertEqual(3, self.r['judge']['edge_overlay_right']['hits'])
        self.assertEqual(4, self.r['judge']['edge_overlay_bottom']['hits'])
        self.assertEqual(0, self.r['judge']['other_process']['steps'], 'no parent read of a foreign answer')

    def test_thin_strips_and_corner_blocks_cover_it(self):
        j = self.r['judge']
        # Order: centre, top, right, bottom, left, top left, top right, bottom right, bottom left.
        for key, hits in (('strip_top', 2), ('strip_right', 3), ('strip_bottom', 4), ('strip_left', 5),
                          ('corner_top_left', 6), ('corner_top_right', 7), ('corner_bottom_right', 8),
                          ('corner_bottom_left', 9)):
            with self.subTest(case=key):
                self.assertEqual(('covered', hits), (j[key]['verdict'], j[key]['hits']))
        # The stated residual: a strip thinner than the 1.1-point edge inset is not seen.
        self.assertEqual(('shown', CANDIDATE_POINTS), (j['strip_right_1pt']['verdict'], j['strip_right_1pt']['hits']))

    def test_a_tiny_control_is_shown_whole_or_covered_at_a_corner(self):
        j = self.r['judge']
        self.assertEqual(('shown', CANDIDATE_POINTS), (j['tiny_shown']['verdict'], j['tiny_shown']['hits']))
        self.assertEqual(('covered', 6), (j['tiny_corner_covered']['verdict'], j['tiny_corner_covered']['hits']))

    def test_rounded_corners_past_the_corner_inset_are_refused(self):
        j = self.r['judge']
        self.assertEqual(('shown', CANDIDATE_POINTS), (j['rounded_r6']['verdict'], j['rounded_r6']['hits']))
        # The page answers at the first corner: covered, never shown.
        self.assertEqual(('covered', 6), (j['rounded_r10']['verdict'], j['rounded_r10']['hits']))
        self.assertEqual(('covered', 6), (j['pill_submit']['verdict'], j['pill_submit']['hits']))

    def test_the_last_probe_must_answer_in_time(self):
        j = self.r['judge']
        self.assertEqual(('unknown', CANDIDATE_POINTS), (j['nothing_at_last_point']['verdict'], j['nothing_at_last_point']['hits']))
        self.assertEqual(('unknown', CANDIDATE_POINTS), (j['last_probe_late']['verdict'], j['last_probe_late']['hits']))
        self.assertEqual(('shown', CANDIDATE_POINTS), (j['last_probe_in_time']['verdict'], j['last_probe_in_time']['hits']))
        self.assertEqual(('unknown', CANDIDATE_POINTS), (j['stop_at_last_point']['verdict'], j['stop_at_last_point']['hits']))
        # Same per-read cap: the late last probe got only the 5 ms left.
        self.assertAlmostEqual(0.005, j['last_probe_late']['budgets'][CANDIDATE_POINTS - 1], places=4)

    def test_whatever_cannot_be_followed_is_unknown(self):
        for key in ('nothing_answers', 'nothing_at_last_point', 'owner_unreadable', 'parent_unreadable', 'cycle',
                    'too_deep', 'top_not_application', 'stop_at_second_point', 'no_time', 'time_runs_out',
                    'no_points', 'nan_point'):
            self.assertEqual('unknown', self.verdict(key), key)
        self.assertEqual(64, self.r['judge']['too_deep']['steps'], 'bounded by HaejoLiveAncestry.maxDepth')

    def test_reads_are_bounded_and_stop_or_no_time_asks_nothing_more(self):
        j = self.r['judge']
        for key, value in j.items():
            for budget in value['budgets']:
                self.assertLessEqual(budget, 0.25 + 1e-6, key)
                self.assertGreater(budget, 0, key)
        self.assertEqual((0, 0), (j['no_time']['hits'], j['no_time']['steps']))
        self.assertEqual(0, j['nan_point']['hits'])
        self.assertEqual(2, j['stop_at_second_point']['hits'], 'the stop lands during the second hit')
        self.assertEqual([0.25, 0.2], [round(b, 5) for b in j['time_runs_out']['budgets']],
                         'each hit gets only the time left')


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class ObservationTests(_Base):
    def o(self, key):
        return self.r['observe'][key]

    def test_every_candidate_gets_a_verdict_never_a_default_pass(self):
        for key, value in self.r['observe'].items():
            self.assertNotIn('none', value['candidate_verdicts'], key)

    def test_every_listable_ordinary_control_gets_a_verdict_never_a_default_pass(self):
        # Only the secure field and the static text (no item either way) go unasked.
        for key, value in self.r['observe'].items():
            unasked = sorted(int(n) for n, verdict in value['verdicts'].items() if verdict == 'none')
            self.assertLessEqual(set(unasked), {36, 37}, key)

    def assert_read_only_excerpt(self, value, gone=(), shown=()):
        """Uncertain: nothing bound, no row, order or place; exact shown names still answer."""
        self.assertIs(value['complete'], False)
        self.assertEqual([], value['bound'])
        wire = value['wire']
        for intent in (Ask('set_amount', row=2, amount=3000), Ask('submit', row=2), Ask('locate', row=1),
                       Ask('locate', query='오른쪽', relative=True)):
            self.assertIsNone(ls.resolve(wire, intent)[0], intent)
        for name in gone:
            self.assertNotIn(name, value['labels'])
            self.assertIsNone(ls.resolve(wire, locate(name))[0], name)
        for name, identifier in shown:
            candidate, why = ls.resolve(wire, locate(name))
            self.assertEqual(identifier, candidate.identifier if candidate else None, why)

    def test_unobstructed_page_binds_every_row_and_lists_every_control(self):
        base = self.o('base')
        self.assertIs(base['complete'], True)
        self.assertEqual(ROWS, base['bound'])
        self.assertEqual(['교통비 금액', '제출', '식비 금액', '제출', '도서비 금액', '제출', '도움말', '탭'], base['labels'])
        self.assertEqual(6 * CANDIDATE_POINTS + 2, base['hits'], 'nine points per candidate, one per control')
        self.assertEqual(set(ls._ITEM_KEYS), set(base['wire_keys']), 'the wire schema is unchanged')

    def test_candidates_are_checked_before_any_ordinary_control(self):
        for key, value in self.r['observe'].items():
            asked = value['asked']
            candidates = [n for n in asked if n in ROWS or 140 <= n < 160]
            if candidates and len(asked) > len(candidates):
                self.assertEqual(candidates, asked[:len(candidates)], key)

    def test_covered_or_clipped_would_be_target_binds_nothing(self):
        for key in ('header_covers_food', 'inner_box_clips_food', 'submit_under_overlay'):
            with self.subTest(form=key):
                value = self.o(key)
                self.assertIs(value['complete'], False)
                self.assertEqual([], value['bound'])
                self.assertIn('covered', value['candidate_verdicts'])
        self.assertNotIn('식비 금액', self.o('header_covers_food')['labels'])
        self.assertNotIn('식비 금액', self.o('inner_box_clips_food')['labels'])

    def test_clipped_or_covered_ordinary_control_is_withheld_and_rows_still_bind(self):
        for key, gone in (('help_clipped_by_scroll_area', '도움말'), ('tab_covered', '탭'),
                          ('tab_other_process', '탭'), ('duplicates_one_clipped', '저장')):
            with self.subTest(form=key):
                value = self.o(key)
                self.assertIs(value['complete'], True)
                self.assertEqual(ROWS, value['bound'])
                self.assertNotIn(gone, value['labels'])
                self.assertIn('covered', value['verdicts'].values(), 'known absent, on reads that all answered')
                wire = value['wire']
                self.assertEqual(ls.resolve(wire, locate(gone)), (None, 'not_found'))
                candidate, why = ls.resolve(wire, Ask('set_amount', row=2, amount=3000))
                self.assertEqual((candidate.identifier, candidate.row), ('haejo-live-food-amount', 2), why)

    def test_a_withheld_control_hides_its_look_alikes_and_never_renumbers_rows(self):
        for key in ('generic_submit_lookalike_clipped', 'generic_amount_lookalike_covered'):
            with self.subTest(form=key):
                value = self.o(key)
                self.assertIs(value['complete'], False, 'a row left out as a look-alike makes it uncertain')
                self.assertEqual([], value['bound'])
                for row in (2, 3):
                    self.assertIsNone(ls.resolve(value['wire'], Ask('set_amount', row=row, amount=3000))[0])
        self.assertNotIn('식비 금액', self.o('generic_amount_lookalike_covered')['labels'])
        self.assertNotIn('제출', self.o('generic_submit_lookalike_clipped')['labels'])

    def test_duplicates(self):
        shown = self.o('duplicates_shown')
        self.assertEqual(['저장', '저장'], [label for label in shown['labels'] if label == '저장'])
        self.assertEqual(ls.resolve(shown['wire'], locate('저장')), (None, 'ambiguous'))
        clipped = self.o('duplicates_one_clipped')
        self.assertNotIn('저장', clipped['labels'], 'the visible twin is not located in the hidden one\'s place')
        self.assertIs(clipped['complete'], True)
        self.assertEqual(ROWS, clipped['bound'])
        self.assertEqual(ls.resolve(clipped['wire'], locate('저장')), (None, 'not_found'))

    def test_secure_and_unusable_elements_are_never_probed(self):
        value = self.o('secure_and_unrelated_covered')
        self.assertNotIn(36, value['asked'])
        self.assertNotIn(37, value['asked'])
        self.assertEqual(self.o('base')['hits'], value['hits'])
        self.assertIs(value['complete'], True)
        self.assertEqual(ROWS, value['bound'])
        self.assertNotIn('비밀번호', value['labels'])

    def test_ordinary_controls_past_their_time_are_never_listed_as_seen(self):
        value = self.o('lookup_out_of_time')
        verdicts = [value['verdicts'][str(n)] for n in range(100, 130)]
        examined = [n for n in value['asked'] if n >= 100]
        self.assertTrue(0 < len(examined) < 30, 'the ordinary controls\' cap was reached')
        # In observation order: what was examined is the first part, all shown; the rest unknown.
        self.assertEqual(list(range(100, 100 + len(examined))), examined)
        # The one taken up when time ran out (mid-read) keeps no half verdict.
        seen = verdicts.count('shown')
        self.assertIn(seen, (len(examined) - 1, len(examined)))
        self.assertEqual(['shown'] * seen + ['unknown'] * (30 - seen), verdicts)
        self.assertEqual([f'버튼{n}' for n in range(seen)],
                         [label for label in value['labels'] if label.startswith('버튼')])
        # No read starts past the reserve; the made-up reads ignore their budget, so one may run on (0.03).
        self.assertLessEqual(value['elapsed'], 2 - 0.2 + 0.03, 'ends at the reserve')
        self.assert_read_only_excerpt(value, gone=['버튼29'], shown=[('버튼0', 'b0'), ('도움말', 'help')])

    def test_an_unexamined_control_hides_its_examined_lookalike(self):
        value = self.o('unexamined_lookalike')
        self.assertEqual('shown', value['verdicts']['100'])
        self.assertEqual('unknown', value['verdicts']['129'])
        self.assert_read_only_excerpt(value, gone=['버튼0'], shown=[('버튼1', 'b1')])

    def test_ordinary_reads_that_did_not_all_answer_are_unknown_never_covered(self):
        for key in ('help_clipped_unknown_area', 'help_path_unreadable', 'ordinary_nothing_answers',
                    'ordinary_owner_unreadable', 'ordinary_parent_unreadable_at_hit'):
            with self.subTest(form=key):
                value = self.o(key)
                self.assertEqual(('unknown', 'shown'), (value['verdicts']['30'], value['verdicts']['31']))
                self.assert_read_only_excerpt(value, gone=['도움말'], shown=[('탭', 'tab'), ('교통비 금액', 'haejo-live-trip-amount')])

    def test_late_stopped_or_clockless_ordinary_pass_leaves_every_rest_unknown(self):
        for key in ('ordinary_read_late', 'ordinary_stopped', 'ordinary_clock_unusable'):
            with self.subTest(form=key):
                value = self.o(key)
                self.assertEqual(['shown'] * 6, value['candidate_verdicts'])
                self.assertEqual(('unknown', 'unknown'), (value['verdicts']['30'], value['verdicts']['31']))
                self.assert_read_only_excerpt(value, gone=['도움말', '탭'],
                                              shown=[('교통비 금액', 'haejo-live-trip-amount')])
        self.assertEqual(6 * CANDIDATE_POINTS + 1, self.o('ordinary_stopped')['hits'], 'nothing asked after the stop')
        self.assertEqual(6 * CANDIDATE_POINTS, self.o('ordinary_clock_unusable')['hits'])
        self.assertEqual(6 * CANDIDATE_POINTS, self.o('ordinary_read_late')['hits'], 'no hit after the late read')

    def test_small_screen_is_examined_whole_and_fast(self):
        value = self.o('small_screen')
        self.assertIs(value['complete'], True)
        self.assertEqual(ROWS, value['bound'])
        self.assertEqual(['shown'] * 7, [value['verdicts'][n] for n in ('30', '31', '100', '101', '102', '103', '104')])
        self.assertEqual(ROWS + [30, 31] + list(range(100, 105)), value['asked'])
        self.assertLess(value['elapsed'], 0.1)
        self.assertEqual(6 * CANDIDATE_POINTS + 7, value['hits'])

    def test_candidates_out_of_time_or_stopped_are_unknown_and_bind_nothing(self):
        late = self.o('candidates_out_of_time')
        self.assertIs(late['complete'], False)
        self.assertEqual([], late['bound'])
        self.assertIn('unknown', late['candidate_verdicts'])
        stop = self.o('stop_during_candidates')
        self.assertIs(stop['complete'], False)
        self.assertEqual([], stop['bound'])
        self.assertEqual(CANDIDATE_POINTS + 2, stop['hits'], 'nothing is asked after the stop')
        self.assertEqual(['shown'] + ['unknown'] * 5, stop['candidate_verdicts'])

    def test_a_thin_cover_or_an_unanswered_last_probe_binds_nothing(self):
        for key, verdicts in (('strip_on_food', ['shown'] * 2 + ['covered'] + ['shown'] * 3),
                              ('corner_on_food', ['shown'] * 2 + ['covered'] + ['shown'] * 3),
                              ('last_candidate_last_probe_unanswered', ['shown'] * 5 + ['unknown'])):
            with self.subTest(form=key):
                value = self.o(key)
                self.assertEqual(verdicts, value['candidate_verdicts'])
                self.assertIs(value['complete'], False)
                self.assertEqual([], value['bound'])

    def test_candidates_past_the_budget_are_listed_read_only_never_bound(self):
        value = self.o('over_candidate_budget')
        self.assertIs(value['complete'], False)
        # Ranks 17 and 18 get no detail read; the overflow pass sees them shown
        # after all sixteen and before any ordinary control, for a read-only listing.
        self.assertEqual(['shown'] * 18, value['candidate_verdicts'])
        asked = value['asked']
        self.assertEqual([150, 151], asked[16:18])
        self.assertLess(asked.index(151), asked.index(30))
        self.assertEqual([], value['bound'])
        self.assertEqual({''}, {item['value'] for item in value['wire']['items']}, 'no value reaches the wire')
        self.assertIn('항목11 금액', value['labels'])
        wire = value['wire']
        self.assertEqual('haejo-live-x11-amount', ls.resolve(wire, locate('항목11 금액'))[0].identifier)
        for intent in (Ask('set_amount', query='항목11 금액', amount=3000), Ask('set_amount', row=17, amount=3000),
                       Ask('locate', row=17)):
            self.assertIsNone(ls.resolve(wire, intent)[0], intent)

    def test_a_shared_path_is_read_once(self):
        base, deep = self.o('base'), self.o('shared_path')
        # Twenty controls ten groups deep: ten shared groups plus one own step each.
        self.assertLessEqual(deep['steps'] - base['steps'], 10 + 20)
        self.assertEqual(base['hits'] + 20, deep['hits'])


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class RecheckTests(_Base):
    OBSERVED = 6 * CANDIDATE_POINTS + 2

    def a(self, key):
        return self.r['recheck'][key]

    def test_unchanged_target_gets_its_one_input_after_the_target_and_pair_are_asked_again(self):
        amount, submit = self.a('amount_unchanged'), self.a('submit_unchanged')
        self.assertEqual(('acted', 1, 0), (amount['type'], amount['writes'], amount['presses']))
        self.assertEqual(('acted', 0, 1), (submit['type'], submit['writes'], submit['presses']))
        self.assertEqual(self.OBSERVED + CANDIDATE_POINTS, amount['hits'])
        self.assertEqual(self.OBSERVED + 2 * CANDIDATE_POINTS, submit['hits'], 'target and pair')
        focus = self.a('amount_focus_unchanged')
        self.assertEqual(('acted', 1, 2), (focus['type'], focus['writes'], focus['rechecks']))
        self.assertEqual(self.OBSERVED + 2 * CANDIDATE_POINTS, focus['hits'], 'asked again after the focus')

    def test_covered_clipped_moved_or_stopped_after_the_card_gets_no_input(self):
        for key, error in (('amount_covered_after_card', 'live_target_changed'),
                           ('amount_edge_covered_after_card', 'live_target_changed'),
                           ('submit_target_covered', 'live_target_changed'),
                           ('submit_pair_covered', 'live_target_changed'),
                           ('submit_pair_other_process', 'live_target_changed'),
                           ('amount_covered_after_focus', 'live_target_changed'),
                           ('scrolled_after_card', 'live_target_changed'),
                           ('scrolled_into_clipping_box', 'live_target_changed'),
                           ('submit_scrolled_under_toolbar', 'live_target_changed'),
                           ('other_window_in_front', 'live_target_changed'),
                           ('stop_during_hit', 'aborted_by_user'),
                           ('submit_stop_during_pair_hit', 'aborted_by_user'),
                           ('amount_strip_top', 'live_target_changed'),
                           ('amount_strip_right', 'live_target_changed'),
                           ('amount_strip_bottom', 'live_target_changed'),
                           ('amount_strip_left', 'live_target_changed'),
                           ('amount_corner_top_left', 'live_target_changed'),
                           ('amount_corner_top_right', 'live_target_changed'),
                           ('amount_corner_bottom_right', 'live_target_changed'),
                           ('amount_corner_bottom_left', 'live_target_changed'),
                           ('submit_target_corner', 'live_target_changed'),
                           ('submit_pair_corner', 'live_target_changed'),
                           ('submit_pair_strip', 'live_target_changed'),
                           ('amount_last_probe_unanswered', 'live_target_changed'),
                           ('submit_pair_last_probe_unanswered', 'live_target_changed'),
                           ('amount_stop_at_last_probe', 'aborted_by_user')):
            with self.subTest(case=key):
                value = self.a(key)
                self.assertEqual(('error', error, 'not_started'), (value['type'], value['error'], value['effect']))
                self.assertEqual((0, 0), (value['writes'], value['presses']))
        self.assertEqual(2, self.a('amount_covered_after_focus')['rechecks'], 'refused at the recheck after focus')

    def test_thin_covers_after_the_card_are_found_at_their_point_under_the_same_budget(self):
        for key, hits in (('amount_strip_top', 2), ('amount_strip_right', 3), ('amount_strip_bottom', 4),
                          ('amount_strip_left', 5), ('amount_corner_top_left', 6), ('amount_corner_top_right', 7),
                          ('amount_corner_bottom_right', 8), ('amount_corner_bottom_left', 9),
                          ('submit_target_corner', 7), ('submit_pair_corner', CANDIDATE_POINTS + 9),
                          ('submit_pair_strip', CANDIDATE_POINTS + 5),
                          ('amount_last_probe_unanswered', CANDIDATE_POINTS),
                          ('submit_pair_last_probe_unanswered', 2 * CANDIDATE_POINTS),
                          ('amount_stop_at_last_probe', CANDIDATE_POINTS),
                          ('submit_stop_during_pair_hit', CANDIDATE_POINTS + 2)):
            with self.subTest(case=key):
                self.assertEqual(self.OBSERVED + hits, self.a(key)['hits'], 'nothing asked after the deciding point')


@unittest.skipUnless(sys.platform == 'darwin', 'macOS helper sources')
class ProductionWiringTests(unittest.TestCase):
    """The helper's live paths call exactly the functions tested above."""

    @classmethod
    def setUpClass(cls):
        source = (ROOT / 'helper' / 'HaejoHelper.swift').read_text()
        start = source.index('func liveObserve(')
        cls.observe = source[start:source.index('\n}\n', start)]
        start = source.index('func liveAct(')
        cls.act = source[start:source.index('\n}\n', start)]
        cls.directive = (ROOT / 'helper' / 'LiveDirective.swift').read_text()

    def test_observation_checks_before_it_builds(self):
        call = self.observe.index('HaejoLiveOcclusion.observe(&facts')
        self.assertLess(self.observe.index('facts.append((index, read))'), call)
        self.assertLess(call, self.observe.index('let front = nativeFrontmostProcessPID()'))
        self.assertLess(call, self.observe.index('HaejoLiveSnapshotBuilder.build('))
        self.assertIn('HaejoLiveReader.hitProbe(pid: scope.pid, window: scope.window)', self.observe)

    def test_recheck_confirms_target_and_pair_before_hashing(self):
        fresh = self.act[self.act.index('freshBinding: {'):self.act.index('func recheck()')]
        self.assertIn('HaejoLiveOcclusion.binding(', fresh)
        self.assertNotRegex(fresh, r'HaejoLiveBinding\.(amount|submit)\(', 'no binding without the hit checks')
        self.assertIn('pair = (paired.index, paired.element, pairedFacts)', fresh)

    def test_hit_probe_asks_the_target_app_only(self):
        start = self.directive.index('static func hitProbe(')
        body = self.directive[start:self.directive.index('private static func unboundedFacts', start)]
        self.assertIn('AXUIElementCopyElementAtPosition(app,', body)
        self.assertNotIn('SystemWide', body)
        # Its own application element per question, the short timeout checked as set, then put back.
        self.assertEqual(1, body.count('let app = AXUIElementCreateApplication(pid)'))
        self.assertLess(body.index('let app = AXUIElementCreateApplication(pid)'), body.index('AXUIElementCopyElementAtPosition'))
        self.assertIn('guard AXUIElementSetMessagingTimeout(app, min(max(timeout, minimumTimeout), messagingTimeout)) == .success', body)
        self.assertIn('defer { _ = AXUIElementSetMessagingTimeout(app, 0) }', body)
        self.assertNotRegex(body, r'AXUIElement(SetAttributeValue|PerformAction)', 'the probe only reads')


if __name__ == '__main__':
    unittest.main()
