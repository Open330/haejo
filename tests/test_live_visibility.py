"""Haejo Live: only what a person can see is a target, and labels arrive whole.

Three ways a would-be target could be counted, bound or highlighted although
the person cannot see it, or seen differently from what the helper read:

* a field or button thinner than the overlay's 4 point ring, judged as read
  before any rounding (a 3.6 point field reaches the wire as 4);
* an amount field whose label would reach the wire cut (over 120 characters
  or 512 bytes) or altered, so Python no longer counts it as a row and every
  row below it shifts onto its neighbour;
* a candidate behind the page's toolbar, outside the page's known visible
  area or on a page that could not be read, still listed in a partial
  snapshot where an exact name would highlight it.

The wires are built by helper/LiveDirective.swift's real
HaejoLiveSnapshotBuilder, compiled with tests/fixtures/live_visibility.swift
in a temporary directory from made-up element facts, then read by the real
live_screen selector and the real runtime with a fake driver. Nothing here
touches AX, an app, the screen, input or the microphone.
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from dataclasses import dataclass
from pathlib import Path

from haejo import live_runtime as lr
from haejo import live_screen as ls

try:
    from tests import test_live_runtime as rt
except ImportError:
    import test_live_runtime as rt

ROOT = Path(__file__).resolve().parents[1]
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'
VIEWPORT = [0, 100, 800, 500]       # the page below a 100 point toolbar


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


# -- made-up element facts -----------------------------------------------------

def amount(key, label, y, value='', frame=None, **extra):
    return dict(role='AXTextField', label=label, identifier=f'haejo-live-{key}-amount',
                frame=frame or [100, y, 160, 30], value=value, **extra)


def submit(key, y, label='제출', **extra):
    return dict(role='AXButton', label=label, identifier=f'haejo-live-{key}-submit', frame=[300, y, 80, 30],
                value=None, **extra)


def plain(label, identifier, frame, role='AXButton'):
    """An ordinary control: no extra reads, so no page or viewport of its own."""
    return dict(role=role, label=label, identifier=identifier, frame=frame, value=None)


def rows(food='식비 금액', food_frame=None, food_y=250, food_extra=None, viewport=None, submit_y=None):
    page = {} if viewport is None else {'viewport': viewport}
    food_extra = dict(page, **(food_extra or {}))
    return [amount('trip', '교통비 금액', 150, '1200', **page), submit('trip', 150, **page),
            amount('food', food, food_y, '800', frame=food_frame, **food_extra),
            submit('food', food_y if submit_y is None else submit_y, **food_extra),
            amount('books', '도서비 금액', 350, '2500', **page), submit('books', 350, **page)]


HELP = plain('도움말', 'help', [500, 450, 80, 30])
LONG_121 = 'x' * 119 + '금액'
EXACT_120 = 'x' * 118 + '금액'
LONG_BYTES = '\U0001F1F0\U0001F1F7' * 64 + ' 금액'        # 67 characters, 519 bytes
FORMAT_INSIDE = '식비\u200b금액'                # still 식비 금액 on the wire
LONG_KEPT = '식비 금액 ' + 'x' * 130                 # cut on the wire, 금액 kept
FOOD_NFD = unicodedata.normalize('NFD', '식비 금액')

FORMS = {
    'baseline': rows() + [HELP],
    'tiny_1x1': rows(food_frame=[100, 250, 1, 1]),
    'thin_1': rows(food_frame=[100, 250, 160, 1]),
    'narrow_3_6': rows(food_frame=[100, 250, 3.6, 30]),         # 4 on the wire
    'short_3_99': rows(food_frame=[100, 250, 160, 3.99]),       # 4 on the wire
    'four': rows(food_frame=[100, 250, 4, 4]),
    'ordinary_tiny': rows() + [plain('작은 도움말', 'tiny-help', [500, 450, 1, 1]), HELP],
    'long_121': rows(food=LONG_121),
    'long_bytes': rows(food=LONG_BYTES),
    'format_inside': rows(food=FORMAT_INSIDE),
    'long_kept': rows(food=LONG_KEPT),
    'exact_120': rows(food=EXACT_120),
    'nfd': rows(food=FOOD_NFD),
    'clipped': rows(food_y=50, viewport=VIEWPORT) + [HELP],
    'straddle': rows(food_y=90, viewport=VIEWPORT) + [HELP],
    'viewport_unknown': rows(viewport=VIEWPORT, food_extra={'viewport': 'unknown'}) + [HELP],
    'ancestry_unknown': rows(viewport=VIEWPORT, food_extra={'ancestry_unknown': True}) + [HELP],
    'visible_in_viewport': rows(viewport=VIEWPORT) + [HELP],
    'over_budget': [amount(f'k{i}', f'항목{i} 금액', 20 + i * 30, frame=[100, 20 + i * 30, 160, 24])
                    for i in range(17)] + [HELP],
    'unlabeled_hidden': [submit('hid', 50, label='', viewport=VIEWPORT), HELP],
}


def _plain_food(form):
    """The middle field with an ordinary author identifier, no fixture pair: only its label makes it a row."""
    return [dict(spec, identifier='food-total') if spec['identifier'] == 'haejo-live-food-amount' else spec
            for spec in form if spec['identifier'] != 'haejo-live-food-submit']


for _name in ('baseline', 'long_121', 'long_bytes', 'format_inside', 'long_kept', 'narrow_3_6'):
    FORMS[_name + '_plain'] = _plain_food(FORMS[_name])

# A hidden would-be target, and a visible ordinary control a single spoken
# name would also match (live_screen ``_ALIASES``, suffixes, case, width,
# field words). Removing the hidden one must not leave the other to be found.
def _alias_pairs():
    """Every name an ``_ALIASES`` entry matches, paired both ways with its key and with each other.

    Entries in the table's order and each alias before the next, so the R2 single-alias
    pairs keep their first places (``lookalike_0`` is still Bold and 굵게).
    """
    pairs = []
    for key, aliases in ls._ALIASES.items():
        for alias in aliases:
            pairs += [(alias, key), (key, alias)]
        pairs += [(a, b) for a in aliases for b in aliases if a != b]
    # Keys that share an alias (글꼴 and 폰트, 글자 크기 and 글꼴 크기, 새로고침 and 새로 고침).
    keys = list(ls._ALIASES)
    pairs += [(a, b) for a in keys for b in keys
              if a != b and set(ls._ALIASES[a]) & set(ls._ALIASES[b]) and (a, b) not in pairs]
    return pairs


LOOKALIKES = _alias_pairs() + [
    ('Submit', '제출 버튼'), ('SUBMIT', 'submit'), ('ＳＵＢＭＩＴ', '제출'),
    ('제출', 'Submit button'), ('저장 버튼', 'Save'),
    # Case, width, spacing and the name words live_screen folds or strips.
    ('SHARE', '공유'), ('공유 버튼', 'Share'), ('Share button', '공유'), ('ＦＯＮＴ', '글꼴'), ('폰트 버튼', 'Font'),
    ('Font Size', '글자 크기'), ('글꼴크기', 'Size'), ('글자크기', 'Font size'), ('ＲＥＦＲＥＳＨ', '새로고침'),
    ('새로 고침 버튼', 'Reload'), ('Refresh button', '새로 고침'), ('RELOAD', '새로고침'),
]
for number, (hidden, shown) in enumerate(LOOKALIKES):
    FORMS[f'lookalike_{number}'] = [submit('hid', 50, label=hidden, viewport=VIEWPORT),
                                    plain(shown, 'shown', [300, 300, 80, 30]), HELP]
FORMS['field_word'] = [amount('food', '식비 금액', 50, '800', viewport=VIEWPORT),
                       plain('식비 칸', 'shown', [300, 300, 80, 30]), HELP]

# The same, with the would-be target outside the window (it is no item at
# all there): its name must still keep a visible look-alike from being found.
OUTSIDE = {'wholly': [5000, 5000, 80, 30], 'partly': [760, 300, 80, 30], 'above': [300, -40, 80, 30],
           'zero': [300, 300, 0.3, 30]}
for _where, _frame in OUTSIDE.items():
    FORMS[f'outside_submit_{_where}'] = [dict(submit('hid', 0, label='Save'), frame=_frame),
                                         plain('저장', 'shown', [300, 300, 80, 30]), HELP]
    FORMS[f'outside_amount_{_where}'] = [dict(amount('food', '식비 금액', 0, '800'), frame=_frame),
                                         plain('식비 금액', 'shown', [300, 300, 80, 30]), HELP]

# Pairs nameKey must keep apart, so the excerpt is not emptied needlessly.
DISTINCT = [('식비 금액', '교통비 금액'), ('저장', '취소'), ('도움말', '제출'), ('Save', 'Save as'),
            ('Font', 'Size'), ('Font', 'Font size'), ('글꼴', '글자 크기'), ('폰트', 'Size'), ('Share', 'Save'),
            ('공유', '저장'), ('Refresh', 'Reset'), ('새로고침', '새 창'), ('Share', 'Share link'),
            ('Font', 'Fonts'), ('Size', 'Sizes'), ('Reload', 'Reload all')]
# A hidden control and a visible one no single spoken name matches both of: the visible
# one stays listed and found.
KEPT = [('Font', 'Size'), ('Size', 'Font'), ('Font size', 'Font'), ('글꼴', 'Size'), ('Font', '글자 크기'),
        ('Share', 'Save'), ('Refresh', 'Reset'), ('새로고침', '새 창'), ('Share', 'Share link')]
for number, (hidden, shown) in enumerate(KEPT):
    FORMS[f'kept_{number}'] = [submit('hid', 50, label=hidden, viewport=VIEWPORT),
                               plain(shown, 'shown', [300, 300, 80, 30]), HELP]


def _codes(text):
    return [ord(ch) for ch in text]


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


class _Helper:
    result = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            sdk = ['-sdk', SDK] if Path(SDK).exists() else []
            names = [name for pair in [(a, b) for a, b in LOOKALIKES] + DISTINCT for name in pair]
            payload = {'forms': [[dict(spec, label=_codes(spec['label'])) for spec in form] for form in FORMS.values()],
                       'keys': [_codes(name) for name in names]}
            with tempfile.TemporaryDirectory(prefix='haejo-live-visibility-') as folder:
                folder = Path(folder)
                shutil.copy(ROOT / 'helper' / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                shutil.copy(ROOT / 'tests' / 'fixtures' / 'live_visibility.swift', folder / 'main.swift')
                built = subprocess.run([swiftc(), '-target', TARGET, *sdk, str(folder / 'LiveDirective.swift'),
                                        str(folder / 'main.swift'), '-o', str(folder / 'harness')],
                                       capture_output=True, text=True, timeout=300)
                if built.returncode != 0:
                    cls.error = built.stderr[-4000:]
                    return None
                ran = subprocess.run([str(folder / 'harness')], input=json.dumps(payload), capture_output=True,
                                     text=True, timeout=60)
                if ran.returncode != 0:
                    cls.error = ran.stderr[-4000:]
                    return None
                out = json.loads(ran.stdout)
            keys = [''.join(map(chr, key)) for key in out['keys']]
            cls.result = {'wires': dict(zip(FORMS, out['wires'])), 'keys': dict(zip(names, keys))}
        return cls.result


def labels(wire):
    return [item['label'] for item in wire['items']]


def by_identifier(wire, identifier):
    found = [item for item in wire['items'] if item['identifier'] == identifier]
    return found[0] if found else None


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class HelperWireTests(unittest.TestCase):
    """The real builder's wire, read by the real selector."""

    @classmethod
    def setUpClass(cls):
        result = _Helper.get()
        if result is None:
            raise AssertionError('helper harness failed: ' + str(_Helper.error))
        cls.wires = result['wires']
        cls.keys = result['keys']

    def wire(self, name):
        return copy.deepcopy(self.wires[name])

    def resolve(self, name, intent):
        return ls.resolve(self.wire(name), intent)

    def assert_nothing_bound(self, wire):
        self.assertIs(wire['complete'], False)
        self.assertEqual([item['identifier'] for item in wire['items'] if item['binding']], [])

    # -- controls: what must keep working

    def test_baseline_binds_every_row_and_row_two_is_food(self):
        wire = self.wire('baseline')
        self.assertIs(wire['complete'], True)
        self.assertEqual(sum(1 for item in wire['items'] if item['binding']), 6)
        for name in ('baseline', 'four', 'exact_120', 'nfd', 'visible_in_viewport'):
            with self.subTest(form=name):
                candidate, why = self.resolve(name, Ask('set_amount', row=2, amount=3000))
                self.assertEqual((candidate.identifier, candidate.row), ('haejo-live-food-amount', 2), why)
                candidate, why = self.resolve(name, Ask('submit', row=2))
                self.assertEqual(candidate.identifier, 'haejo-live-food-submit', why)

    def test_labels_reach_the_wire_whole_in_their_own_form(self):
        self.assertEqual(by_identifier(self.wire('exact_120'), 'haejo-live-food-amount')['label'], EXACT_120)
        nfd = by_identifier(self.wire('nfd'), 'haejo-live-food-amount')
        self.assertEqual(_codes(nfd['label']), _codes(FOOD_NFD))      # never recomposed on the way
        self.assertTrue(nfd['binding'])

    def test_ordinary_tiny_control_stays_listed_and_is_never_a_target(self):
        wire = self.wire('ordinary_tiny')
        self.assertIs(wire['complete'], True)                          # an ordinary control does not
        self.assertEqual(sum(1 for item in wire['items'] if item['binding']), 6)   # cost the form its rows
        self.assertIn('작은 도움말', labels(wire))
        self.assertEqual(self.resolve('ordinary_tiny', locate('작은 도움말')), (None, 'not_visible'))
        self.assertEqual(self.resolve('ordinary_tiny', locate('도움말'))[0].identifier, 'help')
        self.assertEqual(self.resolve('ordinary_tiny', Ask('set_amount', row=2, amount=3000))[0].identifier,
                         'haejo-live-food-amount')

    # -- 1. thinner than the overlay's ring

    def test_thin_field_binds_nothing_and_numbers_no_row(self):
        for name in ('tiny_1x1', 'thin_1', 'narrow_3_6', 'short_3_99'):
            with self.subTest(form=name):
                wire = self.wire(name)
                self.assert_nothing_bound(wire)
                # Its own row is no part of the excerpt: rounded to 4 it would pass for visible.
                self.assertIsNone(by_identifier(wire, 'haejo-live-food-amount'))
                for intent in (Ask('set_amount', row=2, amount=3000), Ask('set_amount', row=3, amount=3000),
                               Ask('submit', row=2), Ask('submit', row=3), Ask('locate', row=2),
                               locate('식비 금액'), Ask('set_amount', query='식비 금액', amount=3000)):
                    self.assertIsNone(self.resolve(name, intent)[0], intent)

    # -- 2. a label the wire would cut or change

    def test_label_cut_short_of_its_amount_word_makes_the_form_uncertain(self):
        for name in ('long_121', 'long_bytes'):
            with self.subTest(form=name):
                wire = self.wire(name)
                self.assert_nothing_bound(wire)
                self.assertIsNone(by_identifier(wire, 'haejo-live-food-amount'))
                # Before: "second" reached the third row, its label cut short of 금액.
                for intent in (Ask('set_amount', row=2, amount=3000), Ask('submit', row=2),
                               Ask('locate', row=2), Ask('set_amount', row=3, amount=3000)):
                    self.assertIsNone(self.resolve(name, intent)[0], intent)

    def test_altered_label_that_still_names_an_amount_stays_an_unbound_row(self):
        for name, shown in (('format_inside', '식비 금액'), ('long_kept', LONG_KEPT[:120])):
            with self.subTest(form=name):
                wire = self.wire(name)
                self.assertIs(wire['complete'], True)
                food = by_identifier(wire, 'haejo-live-food-amount')
                self.assertEqual((food['label'], food['binding']), (shown, ''))   # never bound as read
                self.assertEqual(self.resolve(name, Ask('set_amount', row=2, amount=3000)), (None, 'unbound'))
                self.assertEqual(self.resolve(name, Ask('set_amount', row=3, amount=3000))[0].identifier,
                                 'haejo-live-books-amount')

    def test_second_row_never_reaches_the_third_with_an_ordinary_identifier(self):
        candidate, why = self.resolve('baseline_plain', Ask('set_amount', row=2, amount=3000))
        self.assertEqual(candidate.identifier, 'food-total', why)       # control: the plain row counts
        for name in ('long_121_plain', 'long_bytes_plain', 'narrow_3_6_plain'):
            with self.subTest(form=name):
                self.assert_nothing_bound(self.wire(name))
                for row in (2, 3):
                    self.assertIsNone(self.resolve(name, Ask('set_amount', row=row, amount=3000))[0])
        for name in ('format_inside_plain', 'long_kept_plain'):
            with self.subTest(form=name):
                self.assertIsNone(self.resolve(name, Ask('set_amount', row=2, amount=3000))[0])
                self.assertEqual(self.resolve(name, Ask('set_amount', row=3, amount=3000))[0].identifier,
                                 'haejo-live-books-amount')

    # -- 3. outside the page's visible area, or on a page not read

    def test_unlabeled_hidden_candidate_is_not_listed(self):
        wire = self.wire('unlabeled_hidden')
        self.assertIs(wire['complete'], False)
        self.assertEqual([item['identifier'] for item in wire['items']], ['help'])

    def test_candidate_outside_the_known_page_area_leaves_the_excerpt(self):
        for name in ('clipped', 'straddle', 'viewport_unknown', 'ancestry_unknown'):
            with self.subTest(form=name):
                wire = self.wire(name)
                self.assert_nothing_bound(wire)
                self.assertNotIn('식비 금액', labels(wire))
                self.assertEqual(self.resolve(name, locate('식비 금액')), (None, 'not_found'))
                # The rest of the excerpt still answers an exact name.
                self.assertEqual(self.resolve(name, locate('도움말'))[0].identifier, 'help')
                self.assertEqual(self.resolve(name, locate('교통비 금액'))[0].identifier,
                                 'haejo-live-trip-amount')

    def test_candidate_past_the_read_budget_leaves_the_excerpt(self):
        wire = self.wire('over_budget')
        self.assert_nothing_bound(wire)
        self.assertEqual([label for label in labels(wire) if label.endswith('금액')],
                         [f'항목{i} 금액' for i in range(16)])
        self.assertEqual(self.resolve('over_budget', locate('항목16 금액')), (None, 'not_found'))
        self.assertEqual(self.resolve('over_budget', locate('항목3 금액'))[0].identifier, 'haejo-live-k3-amount')

    def test_outside_window_target_hides_its_visible_lookalike(self):
        for where in OUTSIDE:
            for kind, said in (('submit', '저장'), ('amount', '식비 금액')):
                name = f'outside_{kind}_{where}'
                with self.subTest(form=name):
                    wire = self.wire(name)
                    self.assert_nothing_bound(wire)
                    self.assertEqual([item['value'] for item in wire['items']], [''])
                    # Exactly the unrelated row, under the index it was read at.
                    self.assertEqual([(item['index'], item['identifier']) for item in wire['items']], [(3, 'help')])
                    self.assertEqual(self.resolve(name, locate(said)), (None, 'not_found'))
                    self.assertEqual(self.resolve(name, locate('도움말'))[0].index, 3)

    def test_no_visible_lookalike_is_located_in_a_hidden_ones_place(self):
        names = [f'lookalike_{n}' for n in range(len(LOOKALIKES))] + ['field_word']
        shown = [s for _, s in LOOKALIKES] + ['식비 칸']
        for name, said in zip(names, shown):
            with self.subTest(form=name, said=said):
                wire = self.wire(name)
                self.assertIs(wire['complete'], False)
                self.assertIsNone(by_identifier(wire, 'shown'))
                self.assertIsNone(self.resolve(name, locate(said))[0])
                self.assertEqual(self.resolve(name, locate('도움말'))[0].identifier, 'help')

    def test_every_alias_is_paired_both_ways(self):
        for key, aliases in ls._ALIASES.items():
            for alias in aliases:
                with self.subTest(key=key, alias=alias):
                    self.assertIn((alias, key), LOOKALIKES)
                    self.assertIn((key, alias), LOOKALIKES)
            for a in aliases:
                for b in aliases:
                    if a != b:
                        self.assertIn((a, b), LOOKALIKES)

    def test_visible_control_no_name_shares_stays_listed_and_found(self):
        for number, (hidden, shown) in enumerate(KEPT):
            name = f'kept_{number}'
            with self.subTest(hidden=hidden, shown=shown):
                wire = self.wire(name)
                self.assertIs(wire['complete'], False)           # the hidden one still leaves it uncertain
                self.assertIsNotNone(by_identifier(wire, 'shown'))
                self.assertEqual(self.resolve(name, locate(shown))[0].identifier, 'shown')
                self.assertNotIn(hidden, labels(wire))

    def test_name_key_folds_together_what_one_name_matches(self):
        for hidden, shown in LOOKALIKES:
            with self.subTest(hidden=hidden, shown=shown):
                self.assertEqual(self.keys[hidden], self.keys[shown])
        for a, b in DISTINCT:
            with self.subTest(a=a, b=b):
                self.assertNotEqual(self.keys[a], self.keys[b])


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class HelperRuntimeTests(rt.SessionHarness):
    """The real classifier and selector through the runtime, on the helper's wire."""

    @classmethod
    def setUpClass(cls):
        result = _Helper.get()
        if result is None:
            raise AssertionError('helper harness failed: ' + str(_Helper.error))
        cls.wires = result['wires']

    def final(self, form, text):
        from haejo.live_intent import classify
        from haejo.live_screen import select
        self.setUp()
        wire = copy.deepcopy(self.wires[form])
        driver = rt.FakeDriver(wire['items'], complete=wire['complete'])
        self.pipes.write(rt.req('final', text))
        self.session(driver, classify=classify, select=select).run()
        return self.pipes.replies(), driver

    def test_baseline_offers_row_two(self):
        out, driver = self.final('baseline', '2번 행 금액을 3000원으로')
        self.assertEqual((out[0]['state'], out[0]['row'], out[0]['label']), ('confirm', 2, '식비 금액'))

    def test_no_card_for_any_row_when_a_field_cannot_be_seen_or_read_whole(self):
        for form in ('tiny_1x1', 'narrow_3_6', 'long_121', 'long_bytes', 'clipped', 'over_budget',
                     'long_121_plain', 'narrow_3_6_plain'):
            for text in ('2번 행 금액을 3000원으로', '3번 행 금액을 3000원으로', '2번 행 제출해줘'):
                with self.subTest(form=form, text=text):
                    out, driver = self.final(form, text)
                    self.assertTrue(driver.observes())
                    self.assertEqual([reply['state'] for reply in out], ['held'])
                    self.assertEqual(driver.acts(), [])

    def test_outside_window_target_leaves_no_ring_on_a_lookalike(self):
        for where in OUTSIDE:
            for kind, said in (('submit', '저장'), ('amount', '식비 금액')):
                with self.subTest(where=where, kind=kind):
                    out, driver = self.final(f'outside_{kind}_{where}', f'{said} 어디야')
                    self.assertEqual([reply['state'] for reply in out], ['held'])
                    self.assertNotIn('target_frame', out[0])
                    self.assertEqual(driver.acts(), [])

    def test_hidden_field_is_never_highlighted_by_name(self):
        for form in ('clipped', 'straddle', 'viewport_unknown', 'narrow_3_6', 'lookalike_0'):
            with self.subTest(form=form):
                said = '식비 금액' if form != 'lookalike_0' else LOOKALIKES[0][1]
                out, _ = self.final(form, f'{said} 어디야')
                self.assertEqual(out[0]['state'], 'held')
                self.assertNotIn('target_frame', out[0])
        out, _ = self.final('clipped', '도움말 어디야')
        self.assertEqual((out[0]['state'], out[0]['target_frame']), ('located', [500.0, 450.0, 80.0, 30.0]))

    def test_r3_aliases_never_ring_a_visible_lookalike(self):
        """Said as a person would, through the real classifier: the visible look-alike stays dark."""
        said = {('Share', '공유'): '공유 버튼 어디야', ('Font', '글꼴'): '글꼴 어디야', ('Font', '폰트'): '폰트 어디야',
                ('size', '글자 크기'): '글자 크기 어디야', ('font size', '글꼴 크기'): '글꼴 크기 어디야',
                ('refresh', '새로고침'): '새로고침 어디야', ('새로고침', '새로 고침'): '새로 고침 어디야',
                ('reload', '새로 고침'): '새로 고침 어디야', ('Refresh button', '새로 고침'): '새로고침 어디야',
                ('공유', 'share'): 'find the share button', ('굵게', 'bold'): 'find the bold button'}
        index = {(h.casefold(), s): n for n, (h, s) in enumerate(LOOKALIKES)}
        for (hidden, shown), text in said.items():
            with self.subTest(hidden=hidden, shown=shown, text=text):
                form = f'lookalike_{index[(hidden.casefold(), shown)]}'
                out, driver = self.final(form, text)
                self.assertEqual([reply['state'] for reply in out], ['held'])
                self.assertNotIn('target_frame', out[0])
                self.assertNotIn('label', out[0])
                self.assertEqual(driver.acts(), [])
        out, _ = self.final(f'kept_{KEPT.index(("Font", "Size"))}', 'find the size button')
        self.assertEqual((out[0]['state'], out[0].get('label')), ('located', 'Size'))


# -- Python alone: a wire that claims a thin target ------------------------------

def _thin_rows(frame):
    items = [rt.item(1, 'AXTextField', '교통비 금액', 'haejo-live-trip-amount', '1200', y=100),
             rt.item(2, 'AXButton', '제출', 'haejo-live-trip-submit', y=100),
             rt.item(3, 'AXTextField', '식비 금액', 'haejo-live-food-amount', '800', y=200),
             rt.item(4, 'AXButton', '제출', 'haejo-live-food-submit', y=200),
             rt.item(5, 'AXTextField', '도서비 금액', 'haejo-live-books-amount', '2500', y=300),
             rt.item(6, 'AXButton', '제출', 'haejo-live-books-submit', y=300)]
    for it in items:
        it['frame'][0] = 300 if it['role'] == 'AXButton' else 10
    items[2]['frame'] = list(frame)
    return items


def _live(items):
    return {'epoch': 'a' * 32, 'pid': 4242, 'window_id': 77, 'window_frame': [0, 0, 800, 600],
            'complete': True, 'items': items}


class ScreenGeometryTests(unittest.TestCase):
    """Even a complete, bound wire never makes a thin field a row, a name or a write."""

    THIN = ([10, 200, 1, 1], [10, 200, 3, 22], [10, 200, 100, 3], [10, 200, 3.9, 22], [10, 200, 0, 22])

    def test_thin_bound_field_refuses_rows_names_and_writes(self):
        for frame in self.THIN:
            with self.subTest(frame=frame):
                live = _live(_thin_rows(frame))
                for intent in (Ask('set_amount', row=2, amount=3000), Ask('set_amount', row=3, amount=3000),
                               Ask('submit', row=3), Ask('locate', row=1)):
                    self.assertEqual(ls.resolve(live, intent), (None, 'rows_ambiguous'))
                self.assertEqual(ls.resolve(live, locate('식비 금액')), (None, 'not_visible'))
                self.assertEqual(ls.resolve(live, Ask('set_amount', query='식비 금액', amount=3000)),
                                 (None, 'not_visible'))

    def test_four_points_is_a_target(self):
        live = _live(_thin_rows([10, 200, 4, 4]))
        candidate, _ = ls.resolve(live, Ask('set_amount', row=2, amount=3000))
        self.assertEqual(candidate.identifier, 'haejo-live-food-amount')

    def test_thin_submit_button_is_refused(self):
        items = _thin_rows([10, 200, 100, 22])
        items[3]['frame'] = [300, 200, 2, 22]
        self.assertEqual(ls.resolve(_live(items), Ask('submit', row=2)), (None, 'pair_invalid'))


def _pick(identifier):
    def select(snapshot, intent, *, anchor=None, pointer=None):
        return rt.select_by_identifier(snapshot, rt.Intent(intent.kind, query=identifier), anchor=anchor)
    return select


class RuntimeGateTests(rt.SessionHarness):
    """Whatever selector is plugged in, a thin or outside target gets no card and no ring."""

    def final(self, items, text, mapping):
        driver = rt.FakeDriver(items)
        self.pipes.write(rt.req('final', text))
        identifier = mapping[text].query
        self.session(driver, mapping, select=_pick(identifier)).run()
        return self.pipes.replies(), driver

    def test_custom_selector_cannot_pick_a_target_the_overlay_cannot_show(self):
        for frame in ([10, 200, 1, 1], [10, 200, 3.9, 22], [790, 200, 100, 22], [10, -40, 100, 22]):
            for intent in (rt.Intent('set_amount', query='haejo-live-food-amount', amount=3000),
                           rt.Intent('locate', query='haejo-live-food-amount')):
                with self.subTest(frame=frame, kind=intent.kind):
                    self.setUp()
                    out, driver = self.final(_thin_rows(frame), 'x', {'x': intent})
                    self.assertEqual([(reply['state'], reply['reason']) for reply in out],
                                     [('held', 'target_not_found')])
                    self.assertNotIn('target_frame', out[0])
                    self.assertEqual(driver.acts(), [])

    def test_custom_selector_still_offers_an_ordinary_target(self):
        intent = rt.Intent('set_amount', query='haejo-live-food-amount', amount=3000)
        out, _ = self.final(_thin_rows([10, 200, 100, 22]), 'x', {'x': intent})
        self.assertEqual(out[0]['state'], 'confirm')

    def test_gate_matches_the_selector(self):
        live = _live(_thin_rows([10, 200, 100, 22]))
        for frame, seen in (([10, 200, 4, 4], True), ([10, 200, 3.99, 30], False), ([-0.5, 0, 4, 4], True),
                            ([-0.6, 0, 4, 4], False), ([796.5, 596.5, 4, 4], True)):
            with self.subTest(frame=frame):
                item = dict(live['items'][2], frame=frame)
                self.assertEqual(lr._target_visible(live, item), seen)
                parsed = ls._parse_item(item)
                self.assertEqual(ls._visible(parsed, (0.0, 0.0, 800.0, 600.0)), seen)


if __name__ == '__main__':
    unittest.main()
