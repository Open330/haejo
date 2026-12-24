"""A Live (strict) observation skips the per-element hints Live never uses.

The ordinary walk asks every shown element of a front window for its
secondary actions (one AXUIElementCopyActionNames round trip each) and then
reads popup/menu state for `custom_selects`. Live keeps only obs_id,
truncated, the cursor and the element list, reads each element's facts itself
and has no select operation. The shared walk, observe's window loop and its
select block are sliced from the helper source and run over a synthetic
integer tree (tests/fixtures/live_quick_read.swift); nothing touches
accessibility, the screen or another app. The tests count avoided round
trips; they do not measure or claim a wall-clock saving.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper/HaejoHelper.swift'
FIXTURE = ROOT / 'tests/fixtures/live_quick_read.swift'
SUFFIX = re.compile(r'(, |  )Secondary Actions: [^\n]*$')


def strip_hints(lines):
    return [SUFFIX.sub('', line) for line in lines]


def slices(source):
    walker = source[source.index('func walk(_ el: AXUIElement, depth: Int, out:'):source.index('enum ObservationOmission')]
    observe = source[source.index('func observe(_ target:'):]
    loop = observe[observe.index('    let strictRead: ((ObservationNodeSnapshot?) -> Bool)? = strictTraversal'):
                   observe.index('    let obsID =')]
    selects = observe[observe.index('    let selectsStart'):observe.index('    reply["observation_timing_ms"]')]
    return walker, loop, selects


@unittest.skipUnless(shutil.which('swiftc'), 'Swift toolchain required')
class LiveQuickReadTests(unittest.TestCase):
    out = None

    @classmethod
    def setUpClass(cls):
        walker, loop, selects = slices(HELPER.read_text())
        script = (FIXTURE.read_text().replace('//__WALK__', walker)
                  .replace('//__LOOP__', loop).replace('//__SELECTS__', selects))
        with tempfile.TemporaryDirectory(prefix='haejo-live-quick-read-') as folder:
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

    def test_strict_walk_makes_no_secondary_action_reads(self):
        avoided = {}
        for tabs in (12, 90, 160):
            strict, plain = self.out[f'tabs{tabs}_strict'], self.out[f'tabs{tabs}_plain']
            self.assertEqual([], strict['action_reads'], tabs)
            self.assertEqual(0, strict['metric_action_reads'], tabs)
            # The ordinary walk asks every element it shows, in order, once.
            self.assertEqual(plain['elements'], plain['action_reads'], tabs)
            self.assertEqual(len(plain['elements']), plain['metric_action_reads'], tabs)
            self.assertFalse(any('Secondary Actions' in line for line in strict['lines']), tabs)
            self.assertTrue(any('Secondary Actions: ShowMenu' in line for line in plain['lines']), tabs)
            # Per observation, Live now skips one round trip per element it
            # would otherwise have asked (strict shows every tab, up to 160).
            avoided[tabs] = len(strict['elements'])
        # window + tabs + 20 buttons + 3 popups (the unlabeled tab group and
        # web area are walked but not shown, so never asked)
        self.assertEqual({12: 36, 90: 114, 160: 184}, avoided)

    def test_strict_elements_order_labels_and_completeness_are_unchanged(self):
        # At or under the ordinary cap the two walks pick the same elements
        # and lines; only the hint suffix differs.
        strict, plain = self.out['tabs12_strict'], self.out['tabs12_plain']
        for key in ('elements', 'packet_reads', 'visited', 'truncated', 'omissions'):
            self.assertEqual(plain[key], strict[key], key)
        self.assertEqual(strip_hints(plain['lines']), strict['lines'])
        self.assertFalse(strict['truncated'])
        for tabs in (90, 160):
            strict = self.out[f'tabs{tabs}_strict']
            self.assertFalse(strict['truncated'], tabs)
            self.assertEqual([], strict['omissions'], tabs)
            self.assertEqual(list(range(100, 100 + tabs)), [e for e in strict['elements'] if 100 <= e < 1000], tabs)
            self.assertEqual(len(strict['elements']), len(set(strict['elements'])), tabs)
            # Typed indices: line N names element N, in walk order.
            indexed = [int(line.split()[0]) for line in strict['lines'] if line.split()[0].isdigit()]
            self.assertEqual(list(range(len(strict['elements']))), indexed, tabs)
        docs = [line for line in self.out['tabs90_strict']['lines'] if line.endswith('Title: Docs')]
        self.assertEqual(2, len(docs), 'same-title tabs both stay visible')

    def test_ordinary_observation_is_byte_identical_to_the_original_walk(self):
        """The ordinary path runs the R2 snapshot's own code on the same tree."""
        r2 = subprocess.run(['git', 'show', '127f1b1ae9d2f2bca34dd717103a7b44038bb9cc:helper/HaejoHelper.swift'],
                            cwd=ROOT, capture_output=True, text=True, timeout=30)
        if r2.returncode != 0:
            self.skipTest('R2 snapshot tree not available')
        walker, loop, selects = slices(r2.stdout)
        # R2's loop begins at `var lines`; give it the names it expects.
        loop = (' let strictRead: ((ObservationNodeSnapshot?) -> Bool)? = strictTraversal ? observationStrictReadFailed : nil\n'
                + loop[loop.index('    var lines: [String] = []'):])
        script = (FIXTURE.read_text().replace('//__WALK__', walker)
                  .replace('//__LOOP__', loop).replace('//__SELECTS__', selects))
        with tempfile.TemporaryDirectory(prefix='haejo-live-quick-read-r2-') as folder:
            path = Path(folder) / 'main.swift'
            path.write_text(script)
            built = subprocess.run(['swiftc', str(path), '-o', str(Path(folder) / 'run')],
                                   capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            ran = subprocess.run([str(Path(folder) / 'run')], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, ran.returncode, ran.stderr[-4000:])
        before = json.loads(ran.stdout)
        for name in ('tabs12_plain', 'tabs90_plain', 'tabs160_plain', 'windows_plain'):
            self.assertEqual(before[name], self.out[name], name)

    def test_custom_selects_are_read_only_for_ordinary_observations(self):
        for tabs in (12, 90, 160):
            strict, plain = self.out[f'tabs{tabs}_strict'], self.out[f'tabs{tabs}_plain']
            self.assertEqual(0, strict['select_calls'], tabs)
            self.assertFalse(strict['has_custom_selects'], 'absent, never an empty claim')
            self.assertEqual(1, plain['select_calls'], tabs)
            self.assertTrue(plain['has_custom_selects'])
            # The three popups are found from the ordinary tree's own lines.
            self.assertEqual(3, len(plain['custom_selects']), tabs)

    def test_back_windows_keep_the_ordinary_hint_rule(self):
        strict, plain = self.out['windows_strict'], self.out['windows_plain']
        self.assertEqual([], strict['action_reads'])
        self.assertNotIn(900, plain['action_reads'])
        self.assertNotIn(901, plain['action_reads'])
        self.assertIn(0, plain['action_reads'])
        self.assertEqual(plain['elements'], strict['elements'])
        self.assertEqual(strip_hints(plain['lines']), strict['lines'])


class LiveQuickReadSourceTests(unittest.TestCase):
    def test_only_live_observes_strictly_and_live_uses_neither_field(self):
        source = HELPER.read_text()
        self.assertEqual(1, source.count('strictTraversal: true'))
        live = source[source.index('func liveObserve('):]
        live = live[:live.index('\n}\n')]
        self.assertIn('observe(target, requireWindow: true, strictTraversal: true)', live)
        for field in ('custom_selects', '"tree"', 'observation_metrics', 'Secondary Actions', 'secondaryActionsOf'):
            self.assertNotIn(field, live)
        # The strict skip is keyed to the strict flags only.
        walker, _, selects = slices(source)
        self.assertIn('if strictRead == nil {\n            metrics?.secondaryActionReads += 1', walker)
        self.assertEqual(1, walker.count('secondaryActionsOf(el)'))
        self.assertIn('if !strictTraversal {', selects)
        self.assertEqual(1, selects.count('customSelects('))
        # The continuation page is ordinary and keeps its select block.
        cont = source[source.index('func observeContinuation('):source.index('func observe(_ target:')]
        self.assertIn('reply["custom_selects"] = customSelects(p, elements, obsID: obsID, candidates: selectLines)', cont)


if __name__ == '__main__':
    unittest.main()
