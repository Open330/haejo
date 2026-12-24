"""Haejo Live: Unicode forms of amount and submit labels, Python against the helper.

The helper (``HaejoLive.isAmountLabel`` / ``isSubmitLabel``) compares labels
canonically, so a "금액" decomposed to jamo (NFD) is still an amount field and
gets a binding. Python must count the same fields, or every row below a
decomposed one is numbered onto the wrong field. Compatibility look-alikes
("ＡＭＯＵＮＴ", "金額", "금 액") are not amount labels on either side.

Everything is synthetic: hand-built snapshots, and wires built by a copy of
helper/LiveDirective.swift compiled in a temporary directory with made-up
element facts (no AX, no app, no screen, no input).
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
from haejo.live_screen import is_amount_label, is_submit_label, resolve, same_label

try:
    from tests import test_live_runtime as rt
except ImportError:
    import test_live_runtime as rt

ROOT = Path(__file__).resolve().parents[1]
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'
EPOCH = '0123456789abcdef0123456789abcdef'


def nfd(text):
    return unicodedata.normalize('NFD', text)


FOOD_NFC = '식비 금액'
FOOD_NFD = nfd(FOOD_NFC)
# Only the word decomposed, and a half-composed form ("그" + final ㅁ jamo).
FOOD_WORD_NFD = '식비 ' + nfd('금액')
FOOD_HALF = '식비 그\u11b7액'
SUBMIT_NFD = nfd('제출')
WIDE_AMOUNT = '\uff21\uff2d\uff2f\uff35\uff2e\uff34'        # fullwidth "AMOUNT"
WIDE_SUBMIT = '\uff33\uff55\uff42\uff4d\uff49\uff54'        # fullwidth "Submit"
COMPAT_JAMO = '\u3131\u3161\u3141\u3147\u3150\u3131'      # compatibility jamo spelling 금액

# The helper's answers for a native Swift string, measured by compiling
# helper/LiveDirective.swift (``SwiftParityTests`` re-measures them, and the
# bridged form below, when a toolchain is present).
AMOUNT_VECTOR = {
    '금액': True, nfd('금액'): True, FOOD_NFD: True, FOOD_HALF: True, '금애\u11a8': True,
    '\u1100\u1173\u11b7\u110b\u1162\u11a8': True, 'x금액y': True, 'e\u0301금액': True,
    'Amount': True, 'AMOUNT due': True, 'amounT': True, 'AMOUNT\u0130': True, 'AMOUNT\u212a': True,
    '\u0915\u094damount': True, '금액\u1160': True, '\u1160금액': True, '\u11a8금액': True,
    '금액\u102b': True,
    # Not amount labels for a native string: compatibility forms, split
    # words, a word whose last letter is joined by a following mark.
    '금 액': False, '金額': False, WIDE_AMOUNT: False,
    '\uff41\uff4d\uff4f\uff55\uff4e\uff54': False, '\uff21mount': False,
    COMPAT_JAMO: False, '\uffa1': False, '금\u200d액': False,
    '금\u00ad액': False, 'amo\u00adunt': False, 'amount\u0308': False, 'amoun\u1e97': False,
    'amoun\u0165': False, 'a\u0301mount': False, 'Amount\u0307': False, 'amount\u0301x': False,
    '금액\u0301': False, 'amount\ufe0f': False, '금액\u200c': False, 'amount\u200d': False,
    'amount\uff9e': False, 'amount\U0001f3fb': False, '\u1100금액': False, '\ua960금액': False,
    '금액\u11ba': False, '금액\ud7cb': False, '\u1100\u1173\u11b7\u110b\u1162': False, '가\u11a8': False,
    '금액\u0903': False, 'x\u0600금액': False, '\u0600amount': False,
    'amount\uff9f': False, 'amount\U0001f3ff': False,
    '': False, 'Total': False,
}
# Labels a Swift string bridged from NSString (as AX labels may be) calls
# amount although a native Swift string does not: the match touches a Hangul
# jamo, ZWJ, spacing mark or prepended format character. Python counts them:
# an extra amount field is an unbound row and is refused, never a shift.
AMOUNT_BRIDGED_ONLY = frozenset({
    'amount\u200d', '\u1100금액', '\ua960금액', '금액\u11ba', '금액\ud7cb',
    '금액\u0903', 'x\u0600금액', '\u0600amount',
})
# Both forms answer alike for every submit label measured; Python accepts a
# submit label only when both do.
SUBMIT_BRIDGED_ONLY: frozenset[str] = frozenset()

SUBMIT_VECTOR = {
    '제출': True, SUBMIT_NFD: True, ' 제출 ': True, '\u3000제출': True, '제출\u00a0': True, '\t제출': True,
    '\u1680제출': True, '\u200b제출': True, '제출\u200b': True, 'Submit': True, 'SUBMIT': True,
    '\u017fubmit': True, '\u2003Submit\u2003': True, '\u205fSubmit': True,
    WIDE_SUBMIT: False,
    'submit\u0301': False, 'Sub mit': False, '제 출': False, 'subm\u0131t': False,
    'SUBM\u0130T': False, '제출\u2028': False, '제출\n': False, 'submit\u0085': False, '\u180e제출': False,
    '\ufeff제출': False, '\u2060제출': False, '\u000b제출': False, '\u0085제출': False, '\u200c제출': False,
    '\u200d제출': False, '\u2029Submit': False, '\u001fSubmit': False, '\u00adSubmit': False,
    'submit\ufe0f': False, '\u3164제출': False, '\u115f제출': False, '제출\u0301': False, '\u0301제출': False,
    'Send': False, '제출하기': False,
}


@dataclass(frozen=True)
class Intent:
    kind: str
    query: str = ''
    row: int | None = None
    amount: int | None = None
    corrected: bool = False
    relative: bool = False
    submit_forbidden: bool = False


def _hex(n):
    return f'{n:064x}'


def item(index, role, label, frame, *, identifier='', binding='', value='', enabled=True):
    return {'index': index, 'role': role, 'label': label, 'identifier': identifier,
            'frame': list(frame), 'focused': False, 'enabled': enabled, 'binding': binding, 'value': value}


def live(items, *, complete=True):
    return {'epoch': EPOCH, 'pid': 4242, 'window_id': 77, 'window_frame': [0, 0, 800, 600],
            'complete': complete, 'items': items}


ROWS = (('trip', '교통비 금액', 100), ('food', FOOD_NFC, 200), ('books', '도서비 금액', 300))


def form(*, food=FOOD_NFC, values=('', '', ''), submit='제출', food_frame=None, food_binding=True,
         buttons=True, order=(4, 0, 2, 5, 1, 3), food_id='haejo-live-food-amount', food_role='AXTextField'):
    """Three expense rows top to bottom, items listed out of screen order.

    ``order`` gives each element's ``index`` (amount, submit per row), so the
    list order and indexes never happen to match the rows. The middle field's
    label, identifier and role can be replaced.
    """
    items = []
    for number, ((key, label, y), value) in enumerate(zip(ROWS, values)):
        if key == 'food':
            label = food
        frame = food_frame if key == 'food' and food_frame else (100, y, 160, 30)
        bound = food_binding or key != 'food'
        amount_index, submit_index = order[2 * number], order[2 * number + 1]
        role, identifier = (food_role, food_id) if key == 'food' else ('AXTextField', f'haejo-live-{key}-amount')
        items.append(item(amount_index, role, label, frame, identifier=identifier,
                          binding=_hex(amount_index + 1) if bound else '', value=value))
        if buttons:
            items.append(item(submit_index, 'AXButton', submit, (300, y, 80, 30),
                              identifier=f'haejo-live-{key}-submit',
                              binding=_hex(submit_index + 100) if value else ''))
    items.reverse()
    return live(items)


def by_identifier(snapshot, identifier):
    return next(it for it in snapshot['items'] if it['identifier'] == identifier)


def helper_amount(label):
    """(native, bridged) answers of ``HaejoLive.isAmountLabel``, as recorded."""
    native = AMOUNT_VECTOR[label]
    return native, native or label in AMOUNT_BRIDGED_ONLY


def helper_submit(label):
    native = SUBMIT_VECTOR[label]
    return native, native or label in SUBMIT_BRIDGED_ONLY


class LabelRuleTests(unittest.TestCase):
    def test_amount_rule_is_what_either_helper_form_accepts(self):
        self.assertLessEqual(AMOUNT_BRIDGED_ONLY, set(AMOUNT_VECTOR))
        for label in AMOUNT_VECTOR:
            with self.subTest(label=ascii(label)):
                self.assertIs(is_amount_label(label), any(helper_amount(label)))

    def test_submit_rule_is_what_both_helper_forms_accept(self):
        self.assertLessEqual(SUBMIT_BRIDGED_ONLY, set(SUBMIT_VECTOR))
        for label in SUBMIT_VECTOR:
            with self.subTest(label=ascii(label)):
                self.assertIs(is_submit_label(label), all(helper_submit(label)))

    def test_same_label_is_canonical_never_compatible(self):
        self.assertTrue(same_label(FOOD_NFD, FOOD_NFC))
        self.assertTrue(same_label(FOOD_HALF, FOOD_NFC))
        self.assertTrue(same_label(' 식비  금액 ', FOOD_NFC))
        self.assertTrue(same_label('BOLD', 'bold'))
        for label, query in (('식비\uff12 금액', '식비2 금액'), ('\uff22\uff2f\uff2c\uff24', 'bold'), ('식비 금 액', FOOD_NFC),
                             ('식비\u200b 금액', FOOD_NFC), ('식비 금액\u0301', FOOD_NFC), (FOOD_NFC, '')):
            with self.subTest(label=ascii(label), query=ascii(query)):
                self.assertFalse(same_label(label, query))


class WrongRowRegressionTests(unittest.TestCase):
    """The middle row's label is decomposed; row 2 must still be that row."""

    def test_row_two_write_lands_on_row_two_in_every_form(self):
        for food in (FOOD_NFC, FOOD_NFD, FOOD_WORD_NFD, FOOD_HALF):
            for kind in ('set_amount', 'locate'):
                with self.subTest(food=ascii(food), kind=kind):
                    intent = Intent(kind, row=2, amount=50000 if kind == 'set_amount' else None)
                    candidate, reason = resolve(form(food=food), intent)
                    self.assertIsNotNone(candidate, reason)
                    self.assertEqual((candidate.identifier, candidate.row),
                                     ('haejo-live-food-amount', 2))
                    self.assertEqual(candidate.label, food)      # shown as the helper sent it

    def test_rows_around_a_decomposed_row_keep_their_numbers(self):
        snapshot = form(food=FOOD_NFD)
        for row, key in ((1, 'trip'), (3, 'books')):
            with self.subTest(row=row):
                candidate, _ = resolve(snapshot, Intent('set_amount', row=row, amount=7000))
                self.assertEqual((candidate.identifier, candidate.row), (f'haejo-live-{key}-amount', row))
        self.assertEqual(resolve(snapshot, Intent('set_amount', row=4, amount=7000)),
                         (None, 'row_out_of_range'))

    def test_decomposed_row_with_a_value_is_a_snapshot_not_a_tamper(self):
        snapshot = form(food=FOOD_NFD, values=('1200', '18000', '3000'))
        candidate, reason = resolve(snapshot, Intent('set_amount', row=2, amount=50000))
        self.assertEqual((candidate.identifier, candidate.amount, reason),
                         ('haejo-live-food-amount', 18000, 'set_amount'))

    def test_row_submit_with_amount_pairs_the_decomposed_row(self):
        for submit in ('제출', SUBMIT_NFD, ' 제출\u3000', 'Submit'):
            with self.subTest(submit=ascii(submit)):
                snapshot = form(food=FOOD_NFD, values=('1200', '18000', '3000'), submit=submit)
                candidate, reason = resolve(snapshot, Intent('submit', row=2, amount=18000))
                self.assertEqual((candidate.identifier, candidate.row, candidate.amount, reason),
                                 ('haejo-live-food-submit', 2, 18000, 'submit'))
                # The amount of row 3 spoken with row 2 is a mismatch, never row 3's button.
                self.assertEqual(resolve(snapshot, Intent('submit', row=2, amount=3000)),
                                 (None, 'amount_mismatch'))
                candidate, _ = resolve(snapshot, Intent('submit', row=3, amount=3000))
                self.assertEqual(candidate.identifier, 'haejo-live-books-submit')

    def test_unrowed_named_write_accepts_the_canonical_name_only(self):
        snapshot = form(food=FOOD_NFD)
        candidate, _ = resolve(snapshot, Intent('set_amount', query=FOOD_NFC, amount=5000))
        self.assertEqual(candidate.identifier, 'haejo-live-food-amount')
        # A compatibility look-alike alone is not the spoken name.
        self.assertEqual(resolve(form(food='식비\uff12 금액'), Intent('set_amount', query='식비2 금액', amount=5000)),
                         (None, 'row_required'))
        # Next to the real name, it makes the name ambiguous instead of hiding.
        decoy = form(food='식비2 금액')
        decoy['items'].append(item(40, 'AXTextField', '식비\uff12 금액', (100, 400, 160, 30),
                                   identifier='decoy', binding=_hex(41)))
        self.assertEqual(resolve(decoy, Intent('set_amount', query='식비2 금액', amount=5000)),
                         (None, 'ambiguous'))


HALFWIDTH_JAMO = '\uffa1\uffda\uffb1\uffb7\uffc3\uffa1'      # halfwidth compatibility jamo spelling of the word
MATH_AMOUNT = '\U0001d41a\U0001d426\U0001d428\U0001d42e\U0001d427\U0001d42d'   # mathematical bold "amount"

# Text fields a person may read as an amount row, which the label rule (and
# the helper) do not take. Each must veto row numbering, never become a row.
LOOKALIKE_LABELS = (
    '식비 금 액', '식비 금\u00a0액', '식비 금\u3000액', '식비 금-액', '식비 ' + WIDE_AMOUNT, '식비 \uff21mount',
    '식비 ' + COMPAT_JAMO, '식비 ' + HALFWIDTH_JAMO, '식비 금\u200d액', '식비 금\u200b액', '식비 금\u00ad액',
    '식비 금\u0301액', '식비 금\u3164액', 'a m o u n t', '식비 ' + MATH_AMOUNT, '\uff21\u200bmount due',
)
# The expense fixture's amount identifier under a label the rule does not take.
FIXTURE_ID_LABELS = ('', '金額', '食費', '식비', 'Total', '식비 금 액')
# Ordinary fields that must leave the rows alone: unrelated text fields, and
# look-alike captions on elements that are not text fields.
ORDINARY = (('AXTextField', '메모', 'memo'), ('AXTextField', '이름', 'name'), ('AXTextField', 'Account', 'acct'),
            ('AXTextField', 'Mount point', 'mount'), ('AXTextField', '금요일', 'day'),
            ('AXTextField', '현금', 'cash'), ('AXTextField', '', 'blank'), ('AXTextField', '金額', 'han'),
            ('AXStaticText', '식비 금 액', ''), ('AXButton', '식비 ' + WIDE_AMOUNT, 'wide-button'))


def lookalike_forms():
    """(name, snapshot) with a look-alike between, above or below the real rows."""
    for label in LOOKALIKE_LABELS:
        yield ascii(label), form(food=label, food_id='plain-field', food_binding=False)
        for y in (20, 500):
            yield ascii(label) + f'@{y}', form(food=label, food_id='plain-field', food_binding=False,
                                               food_frame=(100, y, 160, 30))
    for label in FIXTURE_ID_LABELS:
        yield 'fixture ' + ascii(label), form(food=label, food_binding=False)


def every_row_intent(rows=4):
    for row in range(1, rows + 1):
        yield Intent('set_amount', row=row, amount=5000)
        yield Intent('locate', row=row)
        yield Intent('submit', row=row)


class LookalikeVetoTests(unittest.TestCase):
    """A field a person may read as an amount row never lets a neighbour be picked."""

    def test_lookalikes_are_never_amount_fields(self):
        for label in LOOKALIKE_LABELS + FIXTURE_ID_LABELS:
            with self.subTest(label=ascii(label)):
                self.assertFalse(is_amount_label(label))

    def test_lookalike_anywhere_refuses_every_row(self):
        for name, snapshot in lookalike_forms():
            for intent in every_row_intent():
                with self.subTest(form=name, kind=intent.kind, row=intent.row):
                    self.assertEqual(resolve(snapshot, intent), (None, 'rows_ambiguous'))

    def test_lookalike_refuses_rows_with_values_and_pairs_too(self):
        # The real rows carry values and valid submit pairs; still no row is numbered.
        for label in ('식비 금 액', '식비 ' + WIDE_AMOUNT):
            snapshot = form(food=label, food_id='plain-field', food_binding=False, values=('1200', '', '3000'))
            for intent in (Intent('submit', row=3, amount=3000), Intent('set_amount', row=2, amount=3000)):
                with self.subTest(label=ascii(label), kind=intent.kind):
                    self.assertEqual(resolve(snapshot, intent), (None, 'rows_ambiguous'))

    def test_bound_lookalike_is_still_never_written(self):
        # Even with a binding (the helper never gives one), it is not a write target.
        for label in ('식비 금 액', '식비 ' + WIDE_AMOUNT):
            with self.subTest(label=ascii(label)):
                snapshot = form(food=label, food_id='plain-field')
                for query in (label, FOOD_NFC, '식비 칸'):
                    candidate, reason = resolve(snapshot, Intent('set_amount', query=query, amount=5000))
                    self.assertIsNone(candidate, reason)

    def test_lone_amount_field_and_lone_pair_shortcuts_refuse_beside_a_lookalike(self):
        def two(label, value=''):
            return live([item(1, 'AXTextField', '교통비 금액', (100, 100, 160, 30),
                              identifier='haejo-live-trip-amount', binding=_hex(1), value=value),
                         item(2, 'AXButton', '제출', (300, 100, 80, 30), identifier='haejo-live-trip-submit',
                              binding=_hex(2) if value else ''),
                         item(3, 'AXTextField', label, (100, 200, 160, 30), identifier='plain-field')])
        for intent, value in ((Intent('set_amount', amount=5000), ''), (Intent('submit'), '1200')):
            with self.subTest(kind=intent.kind):
                self.assertEqual(resolve(two('식비 금 액', value), intent), (None, 'rows_ambiguous'))
                # Control: an ordinary field leaves the shortcut as it was.
                candidate, _ = resolve(two('메모', value), intent)
                self.assertTrue(candidate.identifier.startswith('haejo-live-trip-'))

    def test_lookalike_is_not_found_by_amount_names(self):
        snapshot = form(food='식비 금 액', food_id='plain-field', food_binding=False)
        for query in (FOOD_NFC, '식비 칸', '식비 금액 칸'):
            with self.subTest(query=query):
                candidate, reason = resolve(snapshot, Intent('locate', query=query))
                self.assertIsNone(candidate, reason)

    def test_ordinary_fields_leave_rows_alone(self):
        for role, label, identifier in ORDINARY:
            with self.subTest(role=role, label=ascii(label)):
                snapshot = form(food=label, food_id=identifier, food_role=role, food_binding=False)
                for row, key in ((1, 'trip'), (2, 'books')):
                    candidate, _ = resolve(snapshot, Intent('set_amount', row=row, amount=5000))
                    self.assertEqual((candidate.identifier, candidate.row), (f'haejo-live-{key}-amount', row))
                self.assertEqual(resolve(snapshot, Intent('set_amount', row=3, amount=5000)),
                                 (None, 'row_out_of_range'))

    def test_same_line_rows_still_refuse_without_lookalikes(self):
        overlapping = form(food=FOOD_NFC, food_frame=(500, 105, 160, 30))
        self.assertEqual(resolve(overlapping, Intent('locate', row=1)), (None, 'rows_ambiguous'))


class NoWideningTests(unittest.TestCase):
    """Labels the helper does not call amount or submit stay that way here."""

    def test_look_alike_amount_carrying_a_value_is_refused(self):
        for food in LOOKALIKE_LABELS[:8]:
            with self.subTest(food=ascii(food)):
                snapshot = form(food=food, food_id='plain-field', values=('', '5000', ''))
                self.assertEqual(resolve(snapshot, Intent('locate', row=1)), (None, 'malformed_snapshot'))

    def test_look_alike_submit_never_pairs(self):
        for submit in (WIDE_SUBMIT, '제 출', '제출\u0301', '\u3164제출', '제\u200b출'):
            with self.subTest(submit=ascii(submit)):
                snapshot = form(food=FOOD_NFD, values=('1200', '18000', '3000'), submit=submit)
                self.assertEqual(resolve(snapshot, Intent('submit', row=2, amount=18000)),
                                 (None, 'pair_invalid'))

    def test_glued_amount_is_an_unbound_row_never_a_shift(self):
        # "금액" followed by a spacing mark: the helper binds it only when the
        # label is a bridged string. Python always counts it, so when it is not
        # bound row 2 is refused and row 3 is still the third field.
        snapshot = form(food='식비 금액\u0903', food_binding=False)
        self.assertEqual(resolve(snapshot, Intent('set_amount', row=2, amount=5000)), (None, 'unbound'))
        candidate, _ = resolve(snapshot, Intent('set_amount', row=3, amount=5000))
        self.assertEqual(candidate.identifier, 'haejo-live-books-amount')


class FrameAndLabelChangeTests(unittest.TestCase):
    def test_decomposed_row_sharing_a_line_makes_rows_ambiguous(self):
        clean = form(food=FOOD_NFD, food_frame=(100, 160, 160, 30))
        self.assertEqual(resolve(clean, Intent('locate', row=2))[0].identifier, 'haejo-live-food-amount')
        overlapping = form(food=FOOD_NFD, food_frame=(500, 105, 160, 30))
        self.assertEqual(resolve(overlapping, Intent('set_amount', row=2, amount=5000)), (None, 'rows_ambiguous'))

    def test_decomposed_row_outside_the_window_makes_rows_ambiguous(self):
        hidden = form(food=FOOD_NFD, food_frame=(100, 900, 160, 30))
        self.assertEqual(resolve(hidden, Intent('set_amount', row=2, amount=5000)), (None, 'rows_ambiguous'))
        shown = form(food=FOOD_NFD, food_frame=(100, 560, 160, 30))
        candidate, _ = resolve(shown, Intent('set_amount', row=3, amount=5000))
        self.assertEqual(candidate.identifier, 'haejo-live-food-amount')

    def test_missing_label_fails_closed(self):
        valued = form(food='', values=('', '5000', ''))
        self.assertEqual(resolve(valued, Intent('locate', row=1)), (None, 'malformed_snapshot'))
        keyless = form(food=FOOD_NFD)
        del by_identifier(keyless, 'haejo-live-food-amount')['label']
        self.assertEqual(resolve(keyless, Intent('locate', row=1)), (None, 'malformed_snapshot'))

    def test_label_form_change_between_observations_is_a_change(self):
        # Identity stays on the raw label: the same name in another form is
        # not silently the same element (the helper's binding changes too).
        before = form(values=('1200', '18000', '3000'))
        anchor, _ = resolve(before, Intent('locate', query=FOOD_NFC))
        self.assertEqual(anchor.identifier, 'haejo-live-food-amount')
        candidate, _ = resolve(copy.deepcopy(before), Intent('submit'), anchor=anchor)
        self.assertEqual(candidate.identifier, 'haejo-live-food-submit')
        after = form(food=FOOD_NFD, values=('1200', '18000', '3000'))
        self.assertEqual(resolve(after, Intent('submit'), anchor=anchor), (None, 'anchor_unverified'))


class RuntimeLabelTests(unittest.TestCase):
    def test_amount_field_problem_follows_the_helper_rule(self):
        for food, problem in ((FOOD_NFC, None), (FOOD_NFD, None), (FOOD_HALF, None),
                              ('식비 ' + WIDE_AMOUNT, 'target_not_eligible'), ('식비 금 액', 'target_not_eligible')):
            with self.subTest(food=ascii(food)):
                snapshot = form(food=food)
                self.assertEqual(lr.amount_field_problem(snapshot, by_identifier(snapshot, 'haejo-live-food-amount')),
                                 problem)

    def test_submit_problem_follows_the_helper_rule(self):
        for submit, accepted in ((SUBMIT_NFD, True), (' 제출\u3000', True), ('\u017fubmit', True),
                                 (WIDE_SUBMIT, False), ('제출\n', False), ('\u2028제출', False), ('제 출', False)):
            with self.subTest(submit=ascii(submit)):
                snapshot = form(food=FOOD_NFD, values=('1200', '18000', '3000'), submit=submit)
                problem, pair = lr.submit_problem(snapshot, by_identifier(snapshot, 'haejo-live-food-submit'),
                                                  'com.apple.Safari')
                if accepted:
                    self.assertEqual((problem, pair['identifier']), (None, 'haejo-live-food-amount'))
                else:
                    self.assertEqual((problem, pair), ('submit_not_supported', None))

    def test_spoken_name_reference_is_canonical(self):
        self.assertTrue(lr._same_name(FOOD_NFD, FOOD_NFC))
        self.assertFalse(lr._same_name('식비\uff12 금액', '식비2 금액'))


def _session_rows(food):
    def it(i, role, label, ident, value, x, y, b):
        return {'index': i, 'role': role, 'label': label, 'identifier': ident, 'frame': [x, y, 120, 24],
                'focused': False, 'enabled': True, 'binding': rt.binding(b), 'value': value}
    return [it(9, 'AXTextField', '도서비 금액', 'haejo-live-books-amount', '2500', 100, 300, 5),
            it(8, 'AXButton', '제출', 'haejo-live-books-submit', '', 300, 300, 6),
            it(1, 'AXTextField', '교통비 금액', 'haejo-live-trip-amount', '1200', 100, 100, 1),
            it(2, 'AXButton', '제출', 'haejo-live-trip-submit', '', 300, 100, 2),
            it(4, 'AXTextField', food, 'haejo-live-food-amount', '800', 100, 200, 3),
            it(5, 'AXButton', SUBMIT_NFD, 'haejo-live-food-submit', '', 300, 200, 4)]


class SessionTests(rt.SessionHarness):
    """The real classifier and selector through the runtime, decomposed middle row."""

    def setUp(self):
        super().setUp()
        from haejo.live_intent import classify
        from haejo.live_screen import select
        self.real = dict(classify=classify, select=select)

    def test_row_two_amount_card_and_input_hit_row_two(self):
        for text in ('2번 행 금액을 3000원으로', '두 번째 줄 금액 5만 원으로 바꿔 줘'):
            with self.subTest(text=text):
                self.setUp()
                driver = rt.FakeDriver(_session_rows(FOOD_NFD))
                food = driver.items[4]
                driver.after_act = lambda d, a: food.update(value=a['value'], binding=rt.binding(90))
                s, card = self.offer(driver, None, text, **self.real)
                self.assertEqual((card['row'], card['previous'], card['label']), (2, 800, FOOD_NFD))
                done, out = self.confirm(s, card['token'])
                self.assertEqual(out[-1]['state'], 'verified')
                self.assertEqual([(a[3]['name'], a[3]['element_index']) for a in driver.acts()],
                                 [('set_value', 4)])

    def test_row_two_submit_clicks_row_two(self):
        driver = rt.FakeDriver(_session_rows(FOOD_NFD))
        s, card = self.offer(driver, None, '2번 행 제출해줘', **self.real)
        self.assertEqual((card['kind'], card['row'], card['amount'], card['label']), ('submit', 2, 800, FOOD_NFD))
        done, out = self.confirm(s, card['token'])
        self.assertEqual(out[-1]['state'], 'dispatched')
        self.assertEqual([a[3] for a in driver.acts()], [{'name': 'click', 'element_index': 5}])

    def final_replies(self, rows, text):
        self.setUp()
        driver = rt.FakeDriver(rows)
        self.pipes.write(rt.req('final', text))
        self.real_session(driver).run()
        return self.pipes.replies(), driver

    def real_session(self, driver):
        return self.session(driver, **self.real)

    def test_look_alike_middle_row_offers_no_card_for_any_row(self):
        for label, identifier in (('식비 ' + WIDE_AMOUNT, 'plain-field'), ('식비 금 액', 'plain-field'),
                                  ('식비 ' + COMPAT_JAMO, 'plain-field'), ('', 'haejo-live-food-amount'),
                                  ('金額', 'haejo-live-food-amount')):
            rows = _session_rows(label)
            rows[4].update(identifier=identifier, value='', binding='')
            for text in ('1번 행 금액을 3000원으로', '2번 행 금액을 3000원으로', '3번 행 금액을 3000원으로',
                         '두 번째 줄 금액 5만 원으로 바꿔 줘', '2번 행 제출해줘', '3번 행 제출해줘'):
                with self.subTest(label=ascii(label), text=text):
                    out, driver = self.final_replies(copy.deepcopy(rows), text)
                    # Understood and looked at (not a classifier hold), then held without a card.
                    self.assertTrue(driver.observes())
                    self.assertEqual([(reply['state'], reply['reason']) for reply in out],
                                     [('held', 'target_not_found')])
                    self.assertEqual(driver.acts(), [])

    def test_ordinary_middle_field_keeps_rows(self):
        rows = _session_rows('메모')
        rows[4].update(identifier='memo', value='', binding='')
        driver = rt.FakeDriver(rows)
        s, card = self.offer(driver, None, '2번 행 금액을 3000원으로', **self.real)
        self.assertEqual((card['row'], card['label']), (2, '도서비 금액'))


# -- parity with the helper itself ----------------------------------------------

def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


HARNESS = r'''
import Foundation
import CoreGraphics

let input = try! JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) as! [String: Any]
let page = "http://127.0.0.1:8765/expense"
let scope = HaejoLiveScope(bundle: "com.apple.Safari", pid: 4242, start: 1234.5, windowID: 77,
                           windowFrame: CGRect(x: 0, y: 0, width: 800, height: 600),
                           frontPID: 4242, onScreen: true, windowFront: true)
func onPage(_ f: inout HaejoLiveFacts) { f.web = true; f.webTopLevel = true; f.webArea = 99; f.page = page }
var out: [String: Any] = [:]
// Labels arrive as code points (JSON strings may lose a leading U+FEFF) and are
// judged twice: as a native Swift string and as one bridged from an NSString,
// like a label read from AX may be.
func codes(_ any: Any) -> [UInt32] { (any as! [NSNumber]).map { $0.uint32Value } }
func native(_ codes: [UInt32]) -> String {
    var view = String.UnicodeScalarView(); view.append(contentsOf: codes.map { Unicode.Scalar($0)! }); return String(view)
}
func bridged(_ codes: [UInt32]) -> String {
    let units = Array(native(codes).utf16); return NSString(characters: units, length: units.count) as String
}
func both(_ labels: [Any], _ rule: (String) -> Bool) -> [[Bool]] {
    labels.map { [rule(native(codes($0))), rule(bridged(codes($0)))] }
}
out["amount"] = both(input["amount"] as! [Any], HaejoLive.isAmountLabel)
out["submit"] = both(input["submit"] as! [Any], HaejoLive.isSubmitLabel)
out["intact"] = ((input["amount"] as! [Any]) + (input["submit"] as! [Any])).allSatisfy {
    let c = codes($0)
    return native(c).unicodeScalars.map(\.value) == c && bridged(c).unicodeScalars.map(\.value) == c
}
var wires: [[String: Any]] = []
for rows in input["forms"] as! [[[String: Any]]] {
    var elements: [(index: Int, facts: HaejoLiveFacts)] = []
    for row in rows {
        let key = row["key"] as! String
        let y = CGFloat((row["y"] as! NSNumber).doubleValue)
        var a = HaejoLiveFacts(); a.role = "AXTextField"; a.description = bridged(codes(row["label"]!))
        a.identifier = (row["identifier"] as? String) ?? "haejo-live-\(key)-amount"; a.frame = CGRect(x: 100, y: y, width: 160, height: 30)
        a.enabled = true; a.valueSettable = true; a.value = row["value"] as? String; onPage(&a)
        elements.append((index: elements.count, facts: a))
        var b = HaejoLiveFacts(); b.role = "AXButton"; b.title = bridged(codes(row["submit"]!))
        b.identifier = "haejo-live-\(key)-submit"; b.frame = CGRect(x: 300, y: y, width: 80, height: 30)
        b.enabled = true; b.pressable = true; onPage(&b)
        elements.append((index: elements.count, facts: b))
    }
    let snap = HaejoLiveSnapshotBuilder.build(epoch: "0123456789abcdef0123456789abcdef", obsID: "u1", scope: scope,
                                              elements: elements, complete: true)
    wires.append(snap.wire!)
}
out["wires"] = wires
print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
'''


def _helper_form(food, values, submit='제출', food_id=None):
    rows = [{'key': key, 'label': food if key == 'food' else label, 'y': y, 'value': value, 'submit': submit}
            for (key, label, y), value in zip(ROWS, values)]
    if food_id is not None:
        rows[1]['identifier'] = food_id
    return rows


FORMS = {
    'nfc_empty': _helper_form(FOOD_NFC, ('', '', '')),
    'nfd_empty': _helper_form(FOOD_NFD, ('', '', '')),
    'half_empty': _helper_form(FOOD_HALF, ('', '', '')),
    'nfd_valued': _helper_form(FOOD_NFD, ('1200', '18000', '3000'), SUBMIT_NFD),
    'spaced_empty': _helper_form('식비 금 액', ('', '', '')),
    'fullwidth_empty': _helper_form('식비 ' + WIDE_AMOUNT, ('', '', '')),
    'spaced_plain': _helper_form('식비 금 액', ('1200', '', '3000'), food_id='plain-field'),
    'jamo_plain': _helper_form('식비 ' + COMPAT_JAMO, ('1200', '', '3000'), food_id='plain-field'),
    'fullwidth_plain': _helper_form('식비 ' + WIDE_AMOUNT, ('1200', '', '3000'), food_id='plain-field'),
    'fixture_han': _helper_form('金額', ('1200', '', '3000')),
    'fixture_blank': _helper_form('', ('1200', '', '3000')),
    'memo_plain': _helper_form('메모', ('1200', '', '3000'), food_id='memo'),
}
LOOKALIKE_FORMS = ('spaced_empty', 'fullwidth_empty', 'spaced_plain', 'jamo_plain', 'fullwidth_plain',
                   'fixture_han', 'fixture_blank')


def _codes(text):
    return [ord(ch) for ch in text]


class _Helper:
    result = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            compiler = swiftc()
            sdk = ['-sdk', SDK] if Path(SDK).exists() else []
            labels = {'amount': list(AMOUNT_VECTOR), 'submit': list(SUBMIT_VECTOR)}
            payload = {'amount': [_codes(label) for label in AMOUNT_VECTOR],
                       'submit': [_codes(label) for label in SUBMIT_VECTOR],
                       'forms': [[dict(row, label=_codes(row['label']), submit=_codes(row['submit'])) for row in rows]
                                 for rows in FORMS.values()]}
            with tempfile.TemporaryDirectory(prefix='haejo-live-unicode-') as folder:
                folder = Path(folder)
                shutil.copy(ROOT / 'helper' / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                (folder / 'main.swift').write_text(HARNESS)
                built = subprocess.run([compiler, '-target', TARGET, *sdk, str(folder / 'LiveDirective.swift'),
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
            out['amount'] = {label: tuple(pair) for label, pair in zip(labels['amount'], out['amount'])}
            out['submit'] = {label: tuple(pair) for label, pair in zip(labels['submit'], out['submit'])}
            out['wires'] = dict(zip(FORMS, out['wires']))
            cls.result = out
        return cls.result


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class SwiftParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _Helper.get()
        if cls.r is None:
            raise AssertionError('helper harness failed: ' + str(_Helper.error))

    def test_recorded_vectors_are_the_helpers_answers(self):
        self.assertIs(self.r['intact'], True)       # every label reached Swift unchanged in both forms
        self.assertEqual(self.r['amount'], {label: helper_amount(label) for label in AMOUNT_VECTOR})
        self.assertEqual(self.r['submit'], {label: helper_submit(label) for label in SUBMIT_VECTOR})

    def test_python_never_counts_fewer_amount_fields_than_the_helper(self):
        for label, (native, bridged) in self.r['amount'].items():
            with self.subTest(label=ascii(label)):
                self.assertIs(is_amount_label(label), native or bridged)

    def test_python_submit_rule_needs_both_helper_forms(self):
        for label, (native, bridged) in self.r['submit'].items():
            with self.subTest(label=ascii(label)):
                self.assertIs(is_submit_label(label), native and bridged)

    def test_helper_wire_binds_every_form_and_python_keeps_rows(self):
        for name in ('nfc_empty', 'nfd_empty', 'half_empty'):
            with self.subTest(form=name):
                wire = self.r['wires'][name]
                food = by_identifier(wire, 'haejo-live-food-amount')
                self.assertEqual(len(food['binding']), 64)                 # the helper bound it
                self.assertEqual(food['label'], dict(FORMS[name][1])['label'])  # sent as is, not composed
                candidate, reason = resolve(wire, Intent('set_amount', row=2, amount=50000))
                self.assertEqual((candidate.identifier, candidate.row, reason),
                                 ('haejo-live-food-amount', 2, 'set_amount'))
                self.assertIsNone(lr.amount_field_problem(wire, food))

    def test_helper_wire_submit_with_amount(self):
        wire = self.r['wires']['nfd_valued']
        button = by_identifier(wire, 'haejo-live-food-submit')
        self.assertEqual(len(button['binding']), 64)
        candidate, reason = resolve(wire, Intent('submit', row=2, amount=18000))
        self.assertEqual((candidate.identifier, candidate.amount, reason), ('haejo-live-food-submit', 18000, 'submit'))
        problem, pair = lr.submit_problem(wire, button, 'com.apple.Safari')
        self.assertEqual((problem, pair['identifier']), (None, 'haejo-live-food-amount'))

    def test_helper_never_binds_a_lookalike_and_python_numbers_no_row(self):
        for name in LOOKALIKE_FORMS:
            wire = self.r['wires'][name]
            middle = [it for it in wire['items'] if it['role'] == 'AXTextField'
                      and it['identifier'] not in ('haejo-live-trip-amount', 'haejo-live-books-amount')]
            with self.subTest(form=name):
                # The helper reports the field (or Python could not veto it) and never binds it.
                self.assertEqual(len(middle), 1, wire['items'])
                self.assertEqual(middle[0]['binding'], '')
            for intent in every_row_intent():
                with self.subTest(form=name, kind=intent.kind, row=intent.row):
                    self.assertEqual(resolve(wire, intent), (None, 'rows_ambiguous'))

    def test_helper_wire_with_an_ordinary_middle_field_keeps_rows(self):
        wire = self.r['wires']['memo_plain']
        candidate, _ = resolve(wire, Intent('submit', row=2, amount=3000))
        self.assertEqual((candidate.identifier, candidate.row), ('haejo-live-books-submit', 2))
        candidate, _ = resolve(wire, Intent('set_amount', row=1, amount=5000))
        self.assertEqual(candidate.identifier, 'haejo-live-trip-amount')


if __name__ == '__main__':
    unittest.main()
