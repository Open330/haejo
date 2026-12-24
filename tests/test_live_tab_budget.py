"""Live strict walks read a broad group (many Safari tabs) whole, within the same budgets.

The shared walk and observe's window loop are sliced from the helper source
and run over a synthetic integer tree (tests/fixtures/live_tab_budget.swift).
Nothing touches accessibility, the screen or another app.
"""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper/HaejoHelper.swift'
FIXTURE = ROOT / 'tests/fixtures/live_tab_budget.swift'


def tab_lines(row, title):
    return [line for line in row['lines'] if line.endswith(f'Title: {title}')]


@unittest.skipUnless(shutil.which('swiftc'), 'Swift toolchain required')
class LiveTabBudgetTests(unittest.TestCase):
    out = None

    @classmethod
    def setUpClass(cls):
        source = HELPER.read_text()
        walker = source[source.index('func walk(_ el: AXUIElement, depth: Int, out:'):source.index('enum ObservationOmission')]
        observe = source[source.index('func observe(_ target:'):]
        # From the strict flag on: the live stop latch is part of what runs.
        loop = observe[observe.index('    let strictRead: ((ObservationNodeSnapshot?) -> Bool)? = strictTraversal'):
                       observe.index('    let obsID =')]
        script = FIXTURE.read_text().replace('//__WALK__', walker).replace('//__LOOP__', loop)
        with tempfile.TemporaryDirectory(prefix='haejo-live-tab-budget-') as folder:
            path = Path(folder) / 'main.swift'
            path.write_text(script)
            built = subprocess.run(['swiftc', str(path), '-o', str(Path(folder) / 'run')],
                                   capture_output=True, text=True, timeout=300)
            if built.returncode != 0:
                raise AssertionError(built.stderr[-4000:])
            ran = subprocess.run([str(Path(folder) / 'run')], capture_output=True, text=True, timeout=60)
            if ran.returncode != 0:
                raise AssertionError(ran.stderr[-4000:])
        cls.out = json.loads(ran.stdout)

    def test_ninety_tabs_are_all_read_in_a_strict_walk(self):
        row = self.out['tabs90_strict']
        tabs = [e for e in row['elements'] if 100 <= e < 190]
        self.assertEqual(list(range(100, 190)), tabs, 'every tab, in order, past the ordinary cap of 60')
        self.assertFalse(row['truncated'])
        self.assertEqual([], row['omissions'])
        self.assertEqual([], row['deferred'])
        self.assertIn(4, row['elements'], 'the page after the tab strip is still read')
        self.assertFalse(any('더 있음' in line for line in row['lines']))
        # Two tabs with one title are both shown, so a selector sees the ambiguity.
        self.assertEqual(2, len(tab_lines(row, 'Docs')))

    def test_ordinary_walk_is_unchanged_at_sixty(self):
        row = self.out['tabs90_plain']
        self.assertEqual(list(range(100, 160)), [e for e in row['elements'] if 100 <= e < 190])
        self.assertTrue(row['truncated'])
        self.assertEqual([{'parent': 2, 'start': 60, 'count': 90, 'first': 160, 'depth': 3}], row['omissions'])
        self.assertTrue(any(line.strip() == '… (30개 더 있음)' for line in row['lines']))
        self.assertEqual(0, len(tab_lines(row, 'Docs')), 'past the ordinary cap: unread, not guessed')
        self.assertFalse(set(row['packet_reads']) & set(range(160, 190)), 'nothing past the cap is read')

    def test_past_the_live_cap_is_truncated_and_recorded(self):
        exact = self.out['tabs160_strict']
        self.assertFalse(exact['truncated'])
        self.assertEqual(160, len([e for e in exact['elements'] if e >= 100]))
        for name, count in (('tabs161_strict', 161), ('tabs200_strict', 200)):
            row = self.out[name]
            self.assertTrue(row['truncated'], name)
            self.assertEqual([{'parent': 2, 'start': 160, 'count': count, 'first': 260, 'depth': 3}],
                             row['omissions'], name)
            self.assertEqual(list(range(100, 260)), [e for e in row['elements'] if e >= 100], name)
            self.assertFalse(set(row['packet_reads']) & set(range(260, 100 + count)), name)
            self.assertTrue(any(line.strip() == f'… ({count - 160}개 더 있음)' for line in row['lines']), name)
        plain = self.out['tabs200_plain']
        self.assertEqual([{'parent': 2, 'start': 60, 'count': 200, 'first': 160, 'depth': 3}], plain['omissions'])

    def test_small_screens_read_exactly_the_same_in_both_modes(self):
        for size in ('small', 'tabs60'):
            strict, plain = self.out[f'{size}_strict'], self.out[f'{size}_plain']
            for key in ('lines', 'elements', 'visited', 'packet_reads', 'attr_reads', 'omissions'):
                self.assertEqual(plain[key], strict[key], (size, key))
            self.assertFalse(strict['truncated'])
            self.assertFalse(plain['truncated'])
            self.assertEqual(len(strict['packet_reads']), len(set(strict['packet_reads'])))

    def test_strict_failures_past_the_old_cap_still_make_it_incomplete(self):
        unreadable = self.out['unreadable_strict']
        self.assertTrue(unreadable['truncated'])
        self.assertIn(170, unreadable['packet_reads'])
        deep, plain = self.out['deep_strict'], self.out['deep_plain']
        self.assertTrue(deep['truncated'], 'the depth limit still truncates a strict walk')
        self.assertEqual([], deep['omissions'])
        self.assertTrue(plain['truncated'])
        self.assertEqual(max(e for e in deep['elements'] if e >= 1000), max(e for e in plain['elements'] if e >= 1000),
                         'the depth limit itself is unchanged')

    def test_the_node_budget_still_bounds_a_strict_walk(self):
        single = self.out['global_strict']
        self.assertLessEqual(single['visited'], 2500)
        self.assertEqual(single['visited'], len(single['packet_reads']))
        self.assertTrue(single['deferred'], 'past the budget is deferred, never dropped')
        loop = self.out['global_loop_strict']
        self.assertLessEqual(loop['visited'], 2500)
        self.assertLessEqual(len(loop['packet_reads']), 2500)
        self.assertTrue(loop['truncated'])
        self.assertGreater(loop['frontier'], 0)

    def test_window_shares_still_hold_with_a_wide_front_window(self):
        strict, plain = self.out['windows_strict'], self.out['windows_plain']
        for row in (strict, plain):
            self.assertIn(501, row['elements'])
            self.assertIn(601, row['elements'])
            self.assertLessEqual(row['visited'], 2500)
        self.assertFalse(strict['truncated'])
        self.assertEqual(0, strict['omitted'])
        self.assertEqual(120, len([e for e in strict['elements'] if 100 <= e < 220]))
        self.assertTrue(plain['truncated'])
        self.assertEqual(1, plain['omitted'])
        self.assertEqual(60, len([e for e in plain['elements'] if 100 <= e < 220]))

    def test_a_stop_ends_a_large_strict_observation_at_once(self):
        whole = self.out['big_unstopped']
        self.assertEqual(2500, whole['packet_reads'])
        self.assertEqual(0, whole['raw_stops'])
        self.assertEqual(1, whole['focused_lines'])
        self.assertEqual(len(self.out['stops']), 251)
        for row in self.out['stops']:
            n = row['stop_at']
            with self.subTest(stop_at=n):
                # Nothing is read past the stop, and nothing past it is shown.
                self.assertEqual(min(n, 2500), row['packet_reads'])
                self.assertEqual(0, row['reads_after_stop'])
                self.assertEqual(0, row['attr_after_stop'])
                self.assertEqual(row['elements'], row['element_lines'])
                self.assertLessEqual(row['elements'], row['packet_reads'])
                if n <= 2500:
                    # Latched: asked of the system once more after it said stop.
                    self.assertEqual(1, row['raw_stops'])
                    self.assertTrue(row['truncated'], 'a stopped read is never complete')
                    self.assertEqual(0, row['focused_lines'], 'no late decoration after a stop')
                else:
                    # Past the budget the stop never comes; the tree is still
                    # over budget and so incomplete, and nothing claimed it whole.
                    self.assertEqual(0, row['raw_stops'])
                    self.assertTrue(row['truncated'])

    def test_a_stop_after_the_last_node_still_counts(self):
        # 155 nodes, all read; the stop lands right after the last read.
        row = self.out['tabs150_stop_last']
        self.assertEqual(155, row['packet_reads'])
        self.assertEqual(1, row['raw_stops'])
        self.assertEqual(0, row['attr_after_stop'])
        self.assertTrue(row['truncated'])
        self.assertEqual(0, row['focused_lines'])
        self.assertFalse(self.out['tabs150_resumed']['truncated'], 'the same tree, unstopped, is whole')
        # A stop arriving after every node was walked, while the window block
        # is put together: the final poll still makes it incomplete.
        late = self.out['tabs150_stop_after_walks']
        self.assertEqual(155, late['packet_reads'])
        self.assertEqual(3, late['attr_reads'])
        self.assertEqual(3, self.out['tabs150_resumed']['attr_reads'])
        self.assertEqual(1, late['raw_stops'])
        self.assertTrue(late['truncated'])

    def test_the_ordinary_walk_never_asks_to_stop(self):
        plain, asked = self.out['big_plain'], self.out['big_plain_with_stop']
        self.assertEqual(0, asked['raw_polls'])
        for key in ('packet_reads', 'elements', 'truncated', 'frontier', 'omitted', 'focused_lines', 'visited'):
            self.assertEqual(plain[key], asked[key], key)

    def test_a_fresh_observation_after_a_stop_starts_over(self):
        stopped, resumed = self.out['tabs150_stopped'], self.out['tabs150_resumed']
        self.assertEqual(40, stopped['packet_reads'])
        self.assertTrue(stopped['truncated'])
        self.assertEqual(0, resumed['raw_stops'])
        self.assertFalse(resumed['truncated'])
        self.assertEqual(155, resumed['packet_reads'])
        self.assertEqual(1, resumed['focused_lines'])

    def test_the_walk_stops_even_with_an_unlatched_stop(self):
        row = self.out['raw_walk_stop']
        self.assertEqual(77, len(row['packet_reads']))
        self.assertEqual(0, row['reads_after_stop'])
        self.assertEqual(0, row['attr_after_stop'])
        self.assertTrue(row['truncated'])
        self.assertEqual([], row['omissions'])
        self.assertEqual([], row['deferred'])
        # One poll per unwinding level, never one per remaining node.
        self.assertLessEqual(row['raw_stops'], 8)


class LiveTabBudgetSourceTests(unittest.TestCase):
    def test_only_the_strict_walk_widens_and_continuation_keeps_the_ordinary_cap(self):
        source = HELPER.read_text()
        self.assertIn('let maxChildrenPerNode = 60\n', source)
        self.assertIn('let maxTreeNodes = 2500\n', source)
        walker = source[source.index('func walk(_ el: AXUIElement, depth: Int, out:'):source.index('enum ObservationOmission')]
        self.assertIn('let childLimit = strictRead == nil ? maxChildrenPerNode : max(maxChildrenPerNode, strictChildrenPerNode)',
                      walker)
        self.assertEqual(1, source.count('strictChildrenPerNode = '))
        self.assertNotIn('prefix(maxChildrenPerNode)', walker)
        cont = source[source.index('func observeContinuation('):source.index('func observe(_ target:')]
        self.assertIn('let end = min(count, start + maxChildrenPerNode)', cont)
        self.assertNotIn('strictRead', cont)
        self.assertNotIn('childLimit', cont)


if __name__ == '__main__':
    unittest.main()
