"""Haejo Live: a virtual list's visible rows answer an exact name, and nothing more.

A virtual list recycles a fixed pool of row nodes, so the order the tree lists
the amount fields in rotates against the screen and the visible rows can sit
past the sixteen-candidate detail budget. helper/LiveDirective.swift then
checks up to sixteen more candidates inside the ordinary controls' time
(HaejoLiveOcclusion.recallOverflow): the path, every scroll area on it and all
nine hit points, no value, page, settable, action or focus read. One shown at
all nine points may be listed in an incomplete snapshot for an exact read-only
lookup. Nothing is ever bound or valued, no row is numbered, and anything not
shown, not reached, past the cap or after a stop stays withheld with its name
hidden from look-alikes.

The real LiveDirective.swift is compiled with tests/fixtures/live_virtual.swift
in a temporary directory; the wires it prints are read by the real
live_screen selector. Nothing here touches AX, an app, the screen or input.
"""
import json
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
INITIAL = list(range(21, 30))           # wholly inside the box at scrollTop 815
SCROLLED = list(range(24, 33))          # at scrollTop 935
FULL_POINTS = 9                         # HaejoLiveHit.fullPoints: centre, edge middles, corners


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


def name(n):
    return f'항목 {n} 금액'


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
            with tempfile.TemporaryDirectory(prefix='haejo-live-virtual-') as folder:
                folder = Path(folder)
                shutil.copy(ROOT / 'helper' / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                shutil.copy(ROOT / 'tests' / 'fixtures' / 'live_virtual.swift', folder / 'main.swift')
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


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class VirtualListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = _Harness.get()
        if result is None:
            raise AssertionError('virtual harness failed: ' + str(_Harness.error))
        cls.r = result

    def s(self, key):
        return self.r[key]

    def assert_read_only(self, value):
        """Incomplete, nothing bound or valued, no row, order, place or write."""
        self.assertIs(value['complete'], False)
        wire = value['wire']
        self.assertEqual({''}, {item['binding'] for item in wire['items']} | {''})
        self.assertEqual({''}, {item['value'] for item in wire['items']} | {''})
        for intent in (Ask('set_amount', row=1, amount=3000), Ask('set_amount', row=2, amount=3000),
                       Ask('submit', row=1), Ask('locate', row=1), Ask('locate', query='오른쪽', relative=True),
                       Ask('set_amount', query=name(25), amount=3000)):
            self.assertIsNone(ls.resolve(wire, intent)[0], intent)

    def assert_found(self, value, n):
        candidate, why = ls.resolve(value['wire'], locate(name(n)))
        self.assertEqual(f'haejo-live-r{n}-amount', candidate.identifier if candidate else None, why)
        self.assertIsNone(candidate.row)
        self.assertIsNone(candidate.amount)

    def assert_absent(self, value, n):
        self.assertNotIn(n, value['rows'])
        self.assertIsNone(ls.resolve(value['wire'], locate(name(n)))[0])

    def test_visible_rows_past_the_budget_answer_their_exact_name(self):
        for key, visible in (('inner_initial', INITIAL), ('group_initial', INITIAL),
                             ('inner_scrolled', SCROLLED), ('group_scrolled', SCROLLED)):
            with self.subTest(form=key):
                value = self.s(key)
                self.assertEqual(sorted(visible), sorted(value['rows']), 'exactly the rows wholly on screen')
                self.assert_read_only(value)
                for n in visible:
                    self.assert_found(value, n)
        # The visible rows sit past the detail budget in the tree's order.
        initial = self.s('inner_initial')
        self.assertTrue(all(initial['ranks'][str(n)] > 16 for n in INITIAL))
        self.assertEqual(INITIAL, initial['recalled'])

    def test_rotation_follows_the_screen_and_never_keeps_a_row_that_left(self):
        before, after = self.s('inner_initial'), self.s('inner_scrolled')
        for n in (21, 22, 23):                      # visible before, above the box after
            self.assertIn(n, before['rows'])
            self.assert_absent(after, n)
        for n in (30, 31, 32):                      # within the budget now, by their rank
            self.assertLessEqual(after['ranks'][str(n)], 16)
            self.assertNotIn(n, after['recalled'])
            self.assert_found(after, n)
        for value in (before, after):               # rows cut by the box edge: never listed
            for n in (20, 30) if value is before else (23, 33):
                self.assert_absent(value, n)

    def test_short_list_within_the_budget_still_binds(self):
        value = self.s('short_list')
        self.assertIs(value['complete'], True)
        self.assertEqual([], value['recalled'])
        amounts = [item for item in value['wire']['items'] if item['role'] == 'AXTextField']
        self.assertEqual(10, len(amounts))
        self.assertTrue(all(item['binding'] and item['value'] for item in amounts))

    def test_unknown_scroll_area_recalls_nothing(self):
        value = self.s('box_frame_unreadable')
        self.assertEqual([], value['recalled'])
        self.assert_read_only(value)
        for n in INITIAL:
            self.assert_absent(value, n)

    def test_out_of_time_or_stopped_keeps_the_rest_withheld(self):
        late = self.s('out_of_time')
        self.assertEqual(INITIAL[:len(late['recalled'])], late['recalled'], 'a prefix, in the tree\'s order')
        self.assertTrue(0 < len(late['recalled']) < len(INITIAL))
        self.assert_read_only(late)
        for n in INITIAL[len(late['recalled']):]:
            self.assertEqual('unknown', late['verdicts'][str(n)])
            self.assert_absent(late, n)
        stop = self.s('stopped')
        self.assertEqual([21], stop['recalled'])
        self.assertEqual(FULL_POINTS + 2, stop['hits'], 'nothing asked after the stop')
        self.assert_read_only(stop)
        self.assert_found(stop, 21)
        for n in INITIAL[1:]:
            self.assert_absent(stop, n)

    def test_past_the_cap_nothing_is_asked_or_listed(self):
        value = self.s('past_the_cap')
        self.assertEqual([], value['recalled'])
        self.assertEqual([], value['rows'])
        self.assertTrue(all(rank > 32 for n, rank in value['ranks'].items() if 36 <= int(n) <= 44))
        self.assertEqual([], [n for n in value['asked'] if 36 <= n <= 44])
        self.assert_read_only(value)

    def test_duplicate_names_answer_nothing(self):
        both = self.s('twins_both_visible')
        self.assertEqual(ls.resolve(both['wire'], locate(name(25))), (None, 'ambiguous'))
        hidden = self.s('twin_hidden')
        self.assertIn(25, hidden['recalled'])
        self.assert_absent(hidden, 25)              # its twin off screen hides it
        self.assert_found(hidden, 26)

    def test_covered_nested_secure_or_forged_rows_are_withheld(self):
        for key, n in (('covered_row', 24), ('forged_on_covered_row', 24), ('nested_frame_row', 26)):
            with self.subTest(form=key):
                value = self.s(key)
                self.assertNotIn(n, value['recalled'])
                self.assert_absent(value, n)
                self.assert_read_only(value)
                self.assert_found(value, 21)
        # Past the budget only `.shown` is ever written; anything else keeps `.unknown`.
        for key in ('covered_row', 'forged_on_covered_row', 'nested_frame_row'):
            self.assertEqual('unknown', self.s(key)['verdicts']['24' if 'covered' in key else '26'], key)
        secure = self.s('secure_row')
        self.assertNotIn(23, secure['asked'])
        self.assertNotIn(23, secure['rows'])


if __name__ == '__main__':
    unittest.main()
