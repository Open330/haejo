import copy
import unittest
from dataclasses import dataclass, replace

from haejo.live_intent import classify
from haejo.live_screen import Candidate, resolve, select

EPOCH = '0123456789abcdef0123456789abcdef'


def _hex(n):
    return f'{n:064x}'


@dataclass(frozen=True)
class Intent:
    kind: str
    query: str = ''
    row: int | None = None
    amount: int | None = None
    corrected: bool = False
    reason: str = ''
    flow_name: str = ''


def item(index, role, label, frame, *, identifier='', focused=False, enabled=True, binding='',
         value=''):
    return {'index': index, 'role': role, 'label': label, 'identifier': identifier,
            'frame': list(frame), 'focused': focused, 'enabled': enabled, 'binding': binding,
            'value': value}


def live(items, *, complete=True, window=(0, 0, 800, 600)):
    return {'epoch': EPOCH, 'pid': 4242, 'window_id': 77, 'window_frame': list(window),
            'complete': complete, 'items': items}


def amount_field(index, y, key, value='1000', **extra):
    return item(index, 'AXTextField', extra.pop('label', '금액'), (100, y, 120, 24),
                identifier=f'haejo-live-{key}-amount', binding=_hex(index + 1), value=value, **extra)


def submit_button(index, y, key, label='제출', **extra):
    return item(index, 'AXButton', label, (240, y, 60, 24),
                identifier=f'haejo-live-{key}-submit', binding=_hex(index + 100), **extra)


def expense_form():
    return live([
        amount_field(0, 100, 'a', '1000'), submit_button(1, 100, 'a'),
        amount_field(2, 150, 'b', '2000'), submit_button(3, 150, 'b'),
        amount_field(4, 200, 'c', '3000'), submit_button(5, 200, 'c'),
    ])


def toolbar(**focus):
    return live([
        item(0, 'AXButton', 'Bold', (10, 10, 30, 20), identifier='bold', **focus.get('bold', {})),
        item(1, 'AXButton', 'Italic', (45, 10, 30, 20), identifier='italic', **focus.get('italic', {})),
        item(2, 'AXButton', 'Underline', (80, 10, 30, 20), identifier='underline'),
        item(3, 'AXGroup', 'Toolbar', (0, 0, 800, 40)),
    ])


class SnapshotValidationTests(unittest.TestCase):
    def test_malformed_snapshots_refuse(self):
        good = expense_form()
        bad_cases = []
        for key, value in [('epoch', 'ABC'), ('pid', 0), ('pid', True), ('window_id', -1),
                           ('window_frame', [0, 0, 0, 10]), ('complete', 1), ('items', {})]:
            case = copy.deepcopy(good)
            case[key] = value
            bad_cases.append(case)
        extra = copy.deepcopy(good)
        extra['live_binding'] = _hex(1)
        bad_cases.append(extra)
        missing = copy.deepcopy(good)
        del missing['complete']
        bad_cases.append(missing)
        for frame in ([0, 0, 10], [0, 0, -1, 10], [float('nan'), 0, 1, 1], [0, float('inf'), 1, 1],
                      [True, 0, 1, 1], ['0', 0, 1, 1], [0, 0, 1e12, 1]):
            case = copy.deepcopy(good)
            case['items'][0]['frame'] = frame
            bad_cases.append(case)
        for key, value in [('index', -1), ('index', 1.0), ('role', 'Button'), ('role', ''),
                           ('label', 7), ('label', 'x' * 600), ('label', 'a\nb'),
                           ('enabled', 'yes'), ('focused', None), ('binding', 'ABC'),
                           ('binding', _hex(0xabc).upper()), ('value', '12a'), ('value', '1' * 13),
                           ('value', '-5')]:
            case = copy.deepcopy(good)
            case['items'][0][key] = value
            bad_cases.append(case)
        unknown = copy.deepcopy(good)
        unknown['items'][0]['secure'] = False
        bad_cases.append(unknown)
        duplicate_index = copy.deepcopy(good)
        duplicate_index['items'][1]['index'] = 0
        bad_cases.append(duplicate_index)
        value_on_button = copy.deepcopy(good)
        value_on_button['items'][1]['value'] = '5'
        bad_cases.append(value_on_button)
        bad_cases.extend([None, [], 'live'])
        intent = Intent('set_amount', row=1, amount=5)
        for case in bad_cases:
            with self.subTest(case=case if not isinstance(case, dict) else 'dict'):
                self.assertEqual(resolve(case, intent), (None, 'malformed_snapshot'))
        self.assertIsNotNone(select(good, intent))

    def test_too_many_items_refuse(self):
        items = [item(i, 'AXButton', f'b{i}', (0, 0, 1, 1)) for i in range(4001)]
        self.assertEqual(resolve(live(items), Intent('locate', 'b1')), (None, 'malformed_snapshot'))

    def test_repr_hides_label_and_value(self):
        target = select(expense_form(), Intent('set_amount', row=1, amount=5))
        text = repr(target)
        self.assertNotIn('금액', text)
        self.assertNotIn('1000', text.replace('amount=1000', ''))
        self.assertNotIn("value=", text)
        self.assertNotIn("label=", text)

    def test_unsupported_and_malformed_intents(self):
        for kind in ('stop', 'undo', 'flow', 'nonsense'):
            self.assertEqual(resolve(expense_form(), Intent(kind)), (None, 'unsupported_intent'))
        self.assertEqual(resolve(expense_form(), Intent('set_amount', row='1', amount=5)),
                         (None, 'unsupported_intent'))
        self.assertEqual(resolve(expense_form(), Intent('set_amount', row=True, amount=5)),
                         (None, 'unsupported_intent'))


class SetAmountTests(unittest.TestCase):
    def test_rows_follow_y_order_not_element_order(self):
        form = expense_form()
        form['items'].reverse()
        target = select(form, Intent('set_amount', row=2, amount=5))
        self.assertEqual((target.identifier, target.row, target.amount), ('haejo-live-b-amount', 2, 2000))
        self.assertEqual(target.index, 2)
        self.assertEqual(target.binding, _hex(3))

    def test_row_out_of_range_and_bad_amounts(self):
        form = expense_form()
        for row in (0, -1, 4):
            self.assertEqual(resolve(form, Intent('set_amount', row=row, amount=5)),
                             (None, 'row_out_of_range'))
        for amount in (None, 0, -3, 10 ** 12, True):
            expected = 'unsupported_intent' if amount is True else 'amount_invalid'
            self.assertEqual(resolve(form, Intent('set_amount', row=1, amount=amount)),
                             (None, expected))

    def test_incomplete_snapshot_never_writes(self):
        form = expense_form()
        form['complete'] = False
        self.assertEqual(resolve(form, Intent('set_amount', row=1, amount=5)),
                         (None, 'incomplete_snapshot'))
        self.assertEqual(resolve(form, Intent('submit', row=1)), (None, 'incomplete_snapshot'))

    def test_same_row_overlap_refuses(self):
        form = expense_form()
        form['items'][2]['frame'] = [400, 105, 120, 24]
        self.assertEqual(resolve(form, Intent('set_amount', row=1, amount=5)), (None, 'rows_ambiguous'))

    def test_offscreen_or_zero_size_amount_field_makes_rows_ambiguous(self):
        for frame in ([100, 900, 120, 24], [100, 300, 0, 0], [-500, 100, 120, 24]):
            form = expense_form()
            form['items'][4]['frame'] = frame
            self.assertEqual(resolve(form, Intent('set_amount', row=1, amount=5)),
                             (None, 'rows_ambiguous'), frame)

    def test_disabled_unbound_or_duplicate_rows_refuse_without_shifting(self):
        form = expense_form()
        form['items'][2]['enabled'] = False
        self.assertEqual(resolve(form, Intent('set_amount', row=2, amount=5)), (None, 'disabled'))
        # Row 3 is still the third visible row, not renumbered around the disabled one.
        self.assertEqual(select(form, Intent('set_amount', row=3, amount=5)).identifier,
                         'haejo-live-c-amount')
        form = expense_form()
        form['items'][2]['binding'] = ''
        self.assertEqual(resolve(form, Intent('set_amount', row=2, amount=5)), (None, 'unbound'))
        form = expense_form()
        form['items'][2]['identifier'] = 'haejo-live-a-amount'
        self.assertEqual(resolve(form, Intent('set_amount', row=1, amount=5)),
                         (None, 'identifier_ambiguous'))
        for identifier in ('', '_NS:12', ' padded'):
            form = expense_form()
            form['items'][0]['identifier'] = identifier
            self.assertEqual(resolve(form, Intent('set_amount', row=1, amount=5)),
                             (None, 'identifier_ambiguous'), identifier)

    def test_only_amount_text_fields_are_rows(self):
        items = [
            item(0, 'AXTextField', 'Memo', (100, 50, 120, 24), identifier='memo', binding=_hex(9)),
            item(1, 'AXTextField', 'Amount (USD)', (100, 100, 120, 24), identifier='usd',
                 binding=_hex(1), value='7'),
            item(2, 'AXStaticText', '금액', (10, 100, 50, 24)),
        ]
        target = select(live(items), Intent('set_amount', row=1, amount=8))
        self.assertEqual((target.identifier, target.amount, target.row), ('usd', 7, 1))
        # Single amount field needs no row.
        self.assertEqual(select(live(items), Intent('set_amount', amount=8)).identifier, 'usd')

    def test_unrowed_write_with_many_fields_needs_row_or_verified_anchor(self):
        form = expense_form()
        self.assertEqual(resolve(form, Intent('set_amount', amount=5)), (None, 'row_required'))
        anchor = select(form, Intent('set_amount', row=3, amount=5))
        reordered = expense_form()
        reordered['items'].reverse()
        self.assertEqual(select(reordered, Intent('set_amount', amount=5), anchor=anchor).identifier,
                         'haejo-live-c-amount')
        self.assertEqual(resolve(reordered, Intent('set_amount', amount=5, corrected=True), anchor=anchor),
                         (None, 'row_required'))

    def test_stale_anchor_refuses(self):
        form = expense_form()
        anchor = select(form, Intent('set_amount', row=3, amount=5))
        changed = expense_form()
        changed['items'][4]['value'] = '3001'
        self.assertEqual(resolve(changed, Intent('set_amount', amount=5), anchor=anchor),
                         (None, 'anchor_unverified'))
        moved = expense_form()
        moved['items'][4]['frame'] = [100, 210, 120, 24]
        self.assertEqual(resolve(moved, Intent('set_amount', amount=5), anchor=anchor),
                         (None, 'anchor_unverified'))
        rebound = expense_form()
        rebound['items'][4]['binding'] = _hex(999)
        self.assertEqual(resolve(rebound, Intent('set_amount', amount=5), anchor=anchor),
                         (None, 'anchor_unverified'))
        bad_frame = replace(anchor, frame=(float('nan'), 0, 1, 1))
        self.assertEqual(resolve(form, Intent('set_amount', amount=5), anchor=bad_frame),
                         (None, 'anchor_unverified'))

    def test_named_amount_field_must_be_exact(self):
        items = [
            item(0, 'AXTextField', '식비 금액', (100, 100, 120, 24), identifier='food', binding=_hex(1)),
            item(1, 'AXTextField', '교통 금액', (100, 150, 120, 24), identifier='bus', binding=_hex(2)),
        ]
        self.assertEqual(select(live(items), Intent('set_amount', query='교통 금액', amount=5)).identifier,
                         'bus')
        self.assertEqual(resolve(live(items), Intent('set_amount', query='교통', amount=5)),
                         (None, 'row_required'))


class SubmitTests(unittest.TestCase):
    def test_submit_by_row_returns_button_with_paired_amount(self):
        form = expense_form()
        form['items'].reverse()
        target = select(form, Intent('submit', row=2))
        self.assertEqual((target.role, target.identifier, target.amount, target.row),
                         ('AXButton', 'haejo-live-b-submit', 2000, 2))
        self.assertEqual(resolve(form, Intent('submit', row=2, amount=2000))[1], 'submit')
        self.assertEqual(resolve(form, Intent('submit', row=2, amount=2001)), (None, 'amount_mismatch'))

    def test_submit_without_row_needs_single_pair_or_anchor(self):
        form = expense_form()
        self.assertEqual(resolve(form, Intent('submit')), (None, 'row_required'))
        anchor = select(form, Intent('set_amount', row=1, amount=5))
        self.assertEqual(select(form, Intent('submit'), anchor=anchor).identifier, 'haejo-live-a-submit')
        self.assertEqual(resolve(form, Intent('submit', corrected=True), anchor=anchor),
                         (None, 'row_required'))
        single = live([amount_field(0, 100, 'solo', '450'), submit_button(1, 100, 'solo', label='Submit')])
        target = select(single, Intent('submit'))
        self.assertEqual((target.identifier, target.amount), ('haejo-live-solo-submit', 450))

    def test_single_valid_pair_with_broken_sibling_is_not_single(self):
        form = live([amount_field(0, 100, 'a'), submit_button(1, 100, 'a'),
                     submit_button(2, 150, 'b')])
        self.assertEqual(resolve(form, Intent('submit')), (None, 'row_required'))
        tampered = live([amount_field(0, 100, 'a'), submit_button(1, 100, 'a'),
                         item(2, 'AXButton', '제출', (240, 150, 60, 24), identifier='haejo-live-B-submit',
                              binding=_hex(5))])
        self.assertEqual(resolve(tampered, Intent('submit')), (None, 'row_required'))

    def test_submit_refusals(self):
        cases = {
            'wrong label': (lambda f: f['items'][1].update(label='Send'), 'pair_invalid'),
            'duplicate key': (lambda f: f['items'][3].update(identifier='haejo-live-a-submit'),
                              'pair_invalid'),
            'disabled button': (lambda f: f['items'][1].update(enabled=False), 'disabled'),
            'unbound button': (lambda f: f['items'][1].update(binding=''), 'unbound'),
            'empty amount': (lambda f: f['items'][0].update(value=''), 'amount_invalid'),
            'zero amount': (lambda f: f['items'][0].update(value='0'), 'amount_invalid'),
            'disabled field': (lambda f: f['items'][0].update(enabled=False), 'disabled'),
            'not a button': (lambda f: f['items'][1].update(role='AXLink'), 'pair_invalid'),
        }
        for name, (mutate, reason) in cases.items():
            form = expense_form()
            mutate(form)
            with self.subTest(name):
                self.assertEqual(resolve(form, Intent('submit', row=1)), (None, reason))

    def test_arbitrary_submit_buttons_are_never_targets(self):
        form = live([item(0, 'AXTextField', 'Amount', (100, 100, 120, 24), identifier='amt',
                          binding=_hex(1), value='5'),
                     item(1, 'AXButton', 'Submit', (240, 100, 60, 24), identifier='go',
                          binding=_hex(2))])
        self.assertEqual(resolve(form, Intent('submit')), (None, 'not_found'))
        self.assertEqual(resolve(form, Intent('submit', row=1)), (None, 'not_found'))


class LocateTests(unittest.TestCase):
    def test_named_exact_with_korean_alias(self):
        self.assertEqual(select(toolbar(), Intent('locate', '굵게')).identifier, 'bold')
        self.assertEqual(select(toolbar(), Intent('locate', '굵게 버튼')).identifier, 'bold')
        self.assertEqual(select(toolbar(), Intent('locate', ' bold ')).identifier, 'bold')
        self.assertEqual(resolve(toolbar(), Intent('locate', 'Bol')), (None, 'not_found'))
        self.assertEqual(resolve(toolbar(), Intent('locate', '')), (None, 'no_query'))

    def test_named_duplicates_or_alias_collisions_refuse(self):
        snap = toolbar()
        snap['items'].append(item(9, 'AXButton', '굵게', (500, 10, 30, 20)))
        self.assertEqual(resolve(snap, Intent('locate', '굵게')), (None, 'ambiguous'))
        self.assertEqual(select(snap, Intent('locate', 'Bold')).identifier, 'bold')

    def test_incomplete_snapshot_is_a_visible_excerpt_for_named_locate_only(self):
        # Changed: complete=false used to refuse every locate. Now exact named
        # lookups of a unique visible element work; nothing else does.
        snap = toolbar(italic={'focused': True})
        snap['complete'] = False
        target = select(snap, Intent('locate', '굵게'))
        self.assertEqual((target.identifier, target.row, target.amount), ('bold', None, None))
        self.assertEqual(select(snap, Intent('hold', query='Bold')).identifier, 'bold')
        for intent in (Intent('locate', '이거'), Intent('locate', '옆에 거'),
                       CodedIntent('locate', 'adjacent', relative=True), Intent('locate', row=1),
                       Intent('hold', row=1)):
            self.assertEqual(resolve(snap, intent), (None, 'incomplete_snapshot'), intent)
        self.assertEqual(resolve(snap, Intent('locate', '이거'), pointer=(20.0, 20.0)),
                         (None, 'incomplete_snapshot'))
        duplicate = copy.deepcopy(snap)
        duplicate['items'].append(item(9, 'AXButton', 'Bold', (500, 10, 30, 20)))
        self.assertEqual(resolve(duplicate, Intent('locate', 'Bold')), (None, 'ambiguous'))
        offscreen = copy.deepcopy(snap)
        offscreen['items'][0]['frame'] = [10, 900, 30, 20]
        self.assertEqual(resolve(offscreen, Intent('locate', 'Bold')), (None, 'not_visible'))
        form = expense_form()
        form['complete'] = False
        for intent in (Intent('set_amount', row=1, amount=5), Intent('submit', row=1),
                       Intent('set_amount', query='금액', amount=5)):
            self.assertEqual(resolve(form, intent), (None, 'incomplete_snapshot'))

    def test_here_uses_innermost_pointer_hit_or_unique_focus(self):
        self.assertEqual(select(toolbar(), Intent('locate', '이거'), pointer=(50.0, 20.0)).identifier,
                         'italic')
        self.assertEqual(select(toolbar(), Intent('locate', '여기'), pointer=(300.0, 20.0)).label,
                         'Toolbar')
        self.assertEqual(resolve(toolbar(), Intent('locate', '이거'), pointer=(300.0, 300.0)),
                         (None, 'not_found'))
        # Changed: a pointer outside the window or non-finite is withheld like an
        # absent pointer (previously not_found / pointer_invalid), so only the
        # focus can answer; with no focus there is no reference.
        for withheld in ((5000.0, 5.0), (float('nan'), 1.0), (1.0, float('inf'))):
            self.assertEqual(resolve(toolbar(), Intent('locate', '이거'), pointer=withheld),
                             (None, 'no_reference'))
        self.assertEqual(select(toolbar(italic={'focused': True}), Intent('locate', '이거'),
                                pointer=(5000.0, 5.0)).identifier, 'italic')
        # Changed: a two-item list is accepted like a tuple (JSON gives lists).
        self.assertEqual(select(toolbar(), Intent('locate', '이거'), pointer=[50.0, 20.0]).identifier,
                         'italic')
        for bad in ((1.0,), ('1', 2), (True, 2.0), {'x': 1}, 'here'):
            self.assertEqual(resolve(toolbar(), Intent('locate', '이거'), pointer=bad),
                             (None, 'pointer_invalid'))
        self.assertEqual(resolve(toolbar(), Intent('locate', 'this')), (None, 'no_reference'))
        focused = toolbar(italic={'focused': True})
        self.assertEqual(select(focused, Intent('locate', 'this one')).identifier, 'italic')
        both = toolbar(italic={'focused': True}, bold={'focused': True})
        self.assertEqual(resolve(both, Intent('locate', '이거')), (None, 'ambiguous'))

    def test_overlapping_equal_hits_refuse(self):
        snap = toolbar()
        snap['items'].append(item(9, 'AXButton', 'Shadow', (45, 10, 30, 20)))
        self.assertEqual(resolve(snap, Intent('locate', '이거'), pointer=(50.0, 20.0)),
                         (None, 'ambiguous'))

    def test_neighbors_from_anchor_or_focus(self):
        bold = select(toolbar(), Intent('locate', 'Bold'))
        self.assertEqual(select(toolbar(), Intent('locate', '옆에 거'), anchor=bold).identifier, 'italic')
        reordered = toolbar()
        reordered['items'].reverse()
        for index, entry in enumerate(reordered['items']):
            entry['index'] = index
        self.assertEqual(select(reordered, Intent('locate', '오른쪽 거'), anchor=bold).identifier,
                         'italic')
        focused = toolbar(italic={'focused': True})
        self.assertEqual(select(focused, Intent('locate', 'right one')).identifier, 'underline')
        self.assertEqual(select(focused, Intent('locate', '왼쪽 거')).identifier, 'bold')
        self.assertEqual(resolve(toolbar(), Intent('locate', '옆에 거')), (None, 'no_reference'))
        self.assertEqual(resolve(toolbar(), Intent('locate', '왼쪽 거'), anchor=bold),
                         (None, 'not_found'))

    def test_neighbor_ties_and_stale_anchor_refuse(self):
        bold = select(toolbar(), Intent('locate', 'Bold'))
        tie = toolbar()
        tie['items'].append(item(9, 'AXButton', 'Shadow', (45.5, 12, 30, 20)))
        self.assertEqual(resolve(tie, Intent('locate', '옆에 거'), anchor=bold), (None, 'ambiguous'))
        moved = toolbar()
        moved['items'][0]['frame'] = [12, 10, 30, 20]
        self.assertEqual(resolve(moved, Intent('locate', '옆에 거'), anchor=bold),
                         (None, 'anchor_unverified'))

    def test_an_unnamed_nearest_neighbor_is_not_skipped(self):
        def row(*extra):
            return live([item(0, 'AXTextField', '검색어', (100, 10, 60, 20), focused=True), *extra,
                         item(9, 'AXButton', '삭제', (600, 10, 60, 20))])
        right = Intent('locate', '오른쪽 거')
        icon = item(1, 'AXButton', '', (170, 10, 20, 20), identifier='icon')
        self.assertEqual(resolve(row(icon), right), (None, 'unlabeled'))
        self.assertEqual(resolve(row(dict(icon, frame=[599.5, 10, 20, 20])), right)[1], 'unlabeled')
        # Farther away, on another line, or around/inside the named one: not in between.
        for frame in ((700, 10, 20, 20), (170, 100, 20, 20), (590, 5, 80, 30), (600, 12, 10, 10)):
            with self.subTest(frame=frame):
                self.assertEqual(resolve(row(dict(icon, frame=list(frame))), right)[0].label, '삭제')

    def test_hold_previews_only_named_or_rowed_targets(self):
        target = select(expense_form(), Intent('hold', row=2))
        self.assertEqual((target.identifier, target.row), ('haejo-live-b-amount', 2))
        self.assertEqual(resolve(expense_form(), Intent('hold', row=2))[1], 'preview')
        self.assertEqual(select(toolbar(), Intent('hold', query='굵게')).identifier, 'bold')
        self.assertEqual(resolve(toolbar(), Intent('hold')), (None, 'no_query'))

    def test_inputs_are_not_mutated(self):
        form = expense_form()
        before = copy.deepcopy(form)
        select(form, Intent('submit', row=1))
        select(form, Intent('locate', '금액'))
        self.assertEqual(form, before)


@dataclass(frozen=True)
class CodedIntent(Intent):
    relative: bool = False
    submit_forbidden: bool = False


class ClassifierShapeTests(unittest.TestCase):
    """Fields the concurrent ``live_intent.LiveIntent`` carries beyond the base contract."""

    def test_relative_codes(self):
        bold = select(toolbar(), Intent('locate', 'Bold'))
        for code, expected in (('adjacent', 'italic'), ('right', 'italic'), ('next', 'italic')):
            self.assertEqual(select(toolbar(), CodedIntent('locate', code, relative=True),
                                    anchor=bold).identifier, expected)
        focused = toolbar(italic={'focused': True})
        for code, expected in (('left', 'bold'), ('previous', 'bold')):
            self.assertEqual(select(focused, CodedIntent('locate', code, relative=True)).identifier,
                             expected)
        self.assertEqual(resolve(focused, CodedIntent('locate', 'sideways', relative=True)),
                         (None, 'unsupported_intent'))
        # Without the flag the same word is an exact label lookup.
        self.assertEqual(resolve(focused, CodedIntent('locate', 'adjacent')), (None, 'not_found'))
        self.assertEqual(resolve(focused, CodedIntent('locate', 'right', relative='yes')),
                         (None, 'unsupported_intent'))

    def test_vertical_neighbors_skip_enclosing_container(self):
        form = expense_form()
        form['items'].append(item(6, 'AXGroup', 'Form', (0, 0, 800, 600)))
        anchor = select(form, Intent('hold', row=2))
        self.assertEqual(select(form, CodedIntent('locate', 'down', relative=True),
                                anchor=anchor).identifier, 'haejo-live-c-amount')
        self.assertEqual(select(form, CodedIntent('locate', 'up', relative=True),
                                anchor=anchor).identifier, 'haejo-live-a-amount')

    def test_locate_by_row_previews(self):
        target = select(expense_form(), CodedIntent('locate', row=3))
        self.assertEqual((target.identifier, target.row, target.amount), ('haejo-live-c-amount', 3, 3000))

    def test_submit_forbidden_refuses(self):
        self.assertEqual(resolve(expense_form(), CodedIntent('submit', row=1, submit_forbidden=True)),
                         (None, 'submit_forbidden'))
        self.assertEqual(resolve(expense_form(), CodedIntent('submit', row=1, submit_forbidden=None)),
                         (None, 'submit_forbidden'))
        self.assertIsNotNone(select(expense_form(), CodedIntent('submit', row=1)))

    def test_real_classifier_when_present(self):
        try:
            from haejo.live_intent import classify
        except ImportError:
            self.skipTest('live_intent not available')
        self.assertEqual(select(expense_form(), classify('2번째 줄 금액 5000원으로 바꿔줘')).identifier,
                         'haejo-live-b-amount')
        bold = select(toolbar(), Intent('locate', 'Bold'))
        self.assertEqual(select(toolbar(), classify('옆에 거'), anchor=bold).identifier, 'italic')
        self.assertEqual(select(toolbar(), classify('오른쪽 거'), anchor=bold).identifier, 'italic')


def with_pointer(snap, point):
    snap = copy.deepcopy(snap)
    snap['pointer'] = point
    return snap


class SnapshotPointerTests(unittest.TestCase):
    def test_snapshot_pointer_answers_here(self):
        snap = with_pointer(toolbar(), [50, 20])
        self.assertEqual(select(snap, Intent('locate', '이거')).identifier, 'italic')
        self.assertEqual(select(snap, Intent('hold', query='여기')).identifier, 'italic')
        # Same element under pointer and focus is fine.
        agree = with_pointer(toolbar(italic={'focused': True}), [50, 20])
        self.assertEqual(select(agree, Intent('locate', '이거')).identifier, 'italic')

    def test_pointer_and_focus_on_different_elements_refuse(self):
        snap = with_pointer(toolbar(bold={'focused': True}), [50, 20])
        self.assertEqual(resolve(snap, Intent('locate', '이거')), (None, 'pointer_focus_conflict'))
        self.assertEqual(resolve(snap, CodedIntent('locate', 'adjacent', relative=True)),
                         (None, 'pointer_focus_conflict'))
        # Explicit pointer API follows the same rule.
        self.assertEqual(resolve(toolbar(bold={'focused': True}), Intent('locate', '이거'),
                                 pointer=(50.0, 20.0)), (None, 'pointer_focus_conflict'))
        # A verified anchor is the reference for relative targets; pointer and focus are not consulted.
        bold = select(toolbar(), Intent('locate', 'Bold'))
        self.assertEqual(select(snap, CodedIntent('locate', 'adjacent', relative=True),
                                anchor=bold).identifier, 'italic')

    def test_pointer_on_blank_area_leaves_focus(self):
        snap = with_pointer(toolbar(italic={'focused': True}), [400, 300])
        self.assertEqual(select(snap, Intent('locate', '이거')).identifier, 'italic')
        self.assertEqual(resolve(with_pointer(toolbar(), [400, 300]), Intent('locate', '이거')),
                         (None, 'not_found'))

    def test_pointer_drives_relative_without_anchor(self):
        snap = with_pointer(toolbar(), [50, 20])
        self.assertEqual(select(snap, CodedIntent('locate', 'right', relative=True)).identifier,
                         'underline')
        self.assertEqual(select(snap, CodedIntent('hold', 'left', relative=True)).identifier, 'bold')

    def test_wrong_app_or_nonfinite_pointer_is_withheld(self):
        for point in ([5000, 5], [-10, 20], [float('nan'), 20], [50, float('inf')]):
            snap = with_pointer(toolbar(), point)
            self.assertEqual(resolve(snap, Intent('locate', '이거')), (None, 'no_reference'), point)
            focused = with_pointer(toolbar(bold={'focused': True}), point)
            self.assertEqual(select(focused, Intent('locate', '이거')).identifier, 'bold', point)

    def test_malformed_snapshot_pointer_refuses_snapshot(self):
        for point in ([50], [50, 20, 1], ['50', 20], [True, 20], {'x': 50}, None, 'here'):
            self.assertEqual(resolve(with_pointer(toolbar(), point), Intent('locate', 'Bold')),
                             (None, 'malformed_snapshot'), point)

    def test_explicit_and_snapshot_pointers_must_agree(self):
        snap = with_pointer(toolbar(), [50, 20])
        self.assertEqual(select(snap, Intent('locate', '이거'), pointer=(50.2, 20.0)).identifier, 'italic')
        self.assertEqual(resolve(snap, Intent('locate', '이거'), pointer=(20.0, 20.0)),
                         (None, 'pointer_conflict'))
        # A withheld explicit pointer does not override the helper's.
        self.assertEqual(select(snap, Intent('locate', '이거'), pointer=(9000.0, 1.0)).identifier,
                         'italic')

    def test_overlapping_hits_under_snapshot_pointer_refuse(self):
        snap = with_pointer(toolbar(italic={'focused': True}), [50, 20])
        snap['items'].append(item(9, 'AXButton', 'Shadow', (45, 10, 30, 20)))
        self.assertEqual(resolve(snap, Intent('locate', '이거')), (None, 'ambiguous'))

    def test_pointer_never_selects_a_write(self):
        form = with_pointer(expense_form(), [150, 160])  # over row 2's amount field
        self.assertEqual(resolve(form, Intent('set_amount', amount=5)), (None, 'row_required'))
        self.assertEqual(resolve(form, Intent('set_amount', query='이거', amount=5)),
                         (None, 'row_required'))
        self.assertEqual(resolve(form, Intent('submit')), (None, 'row_required'))
        self.assertEqual(resolve(form, Intent('set_amount', amount=5), pointer=(150.0, 160.0)),
                         (None, 'row_required'))
        # Explicit rows behave exactly as without a pointer.
        for intent in (Intent('set_amount', row=1, amount=5), Intent('submit', row=3)):
            self.assertEqual(resolve(form, intent), resolve(expense_form(), intent))
        # A focused row with a pointer on another row is still no write target.
        focused = with_pointer(expense_form(), [150, 160])
        focused['items'][0]['focused'] = True
        self.assertEqual(resolve(focused, Intent('set_amount', amount=5)), (None, 'row_required'))


class DecoyAndBoundsTests(unittest.TestCase):
    def test_look_alike_and_offscreen_decoys_make_names_ambiguous(self):
        for decoy, frame in (('\uff22\uff4f\uff4c\uff44', (500, 10, 30, 20)), ('Bold\u200b', (500, 10, 30, 20)),
                             (' BOLD  ', (500, 10, 30, 20)), ('Bold', (500, 5000, 30, 20))):
            snap = toolbar()
            snap['items'].append(item(9, 'AXButton', decoy, frame))
            self.assertEqual(resolve(snap, Intent('locate', '굵게')), (None, 'ambiguous'), decoy)
        for harmless in ('Bolder', 'Bold Italic', 'Bo ld'):
            snap = toolbar()
            snap['items'].append(item(9, 'AXButton', harmless, (500, 10, 30, 20)))
            self.assertEqual(select(snap, Intent('locate', '굵게')).identifier, 'bold', harmless)

    def test_decoy_amount_like_labels_are_not_submit_or_rows(self):
        form = expense_form()
        form['items'].append(item(6, 'AXStaticText', '금액', (10, 300, 60, 24)))
        form['items'].append(item(7, 'AXButton', '제출', (240, 300, 60, 24), identifier='haejo-live-z-submit',
                                  binding=_hex(77)))
        self.assertEqual(select(form, Intent('set_amount', row=3, amount=5)).identifier,
                         'haejo-live-c-amount')
        self.assertEqual(resolve(form, Intent('submit', row=3))[1], 'submit')
        self.assertEqual(resolve(form, Intent('submit')), (None, 'row_required'))

    def test_nonfinite_window_geometry_refuses(self):
        for window in ([float('nan'), 0, 800, 600], [0, 0, float('inf'), 600], [0, 0, 800, -1]):
            snap = toolbar()
            snap['window_frame'] = window
            self.assertEqual(resolve(snap, Intent('locate', 'Bold')), (None, 'malformed_snapshot'))

    def test_bounds_match_runtime(self):
        snap = toolbar()
        snap['items'][0]['label'] = 'x' * 1024
        self.assertIsNotNone(select(snap, Intent('locate', 'x' * 1024)))
        snap['items'][0]['label'] = 'x' * 1025
        self.assertEqual(resolve(snap, Intent('locate', 'Italic')), (None, 'malformed_snapshot'))
        snap = toolbar()
        snap['items'][0]['index'] = 1_000_000
        self.assertEqual(resolve(snap, Intent('locate', 'Italic')), (None, 'malformed_snapshot'))


class RealClassifierPhraseTests(unittest.TestCase):
    def setUp(self):
        try:
            from haejo.live_intent import classify
        except ImportError:
            self.skipTest('live_intent not available')
        self.classify = classify

    def test_here_and_this_questions(self):
        snap = with_pointer(toolbar(), [50, 20])
        for text in ('여기 어디야?', '이거 어디야?'):
            self.assertEqual(select(snap, self.classify(text)).identifier, 'italic', text)
            self.assertEqual(select(snap, self.classify(text, final=False)).identifier, 'italic', text)
        focused = toolbar()
        focused['items'][2]['focused'] = True
        self.assertEqual(select(focused, self.classify('이거 어디야?')).identifier, 'underline')
        conflict = with_pointer(focused, [50, 20])
        self.assertEqual(resolve(conflict, self.classify('여기 어디야?')), (None, 'pointer_focus_conflict'))

    def test_correction_to_neighbor_uses_anchor(self):
        bold = select(toolbar(), Intent('locate', 'Bold'))
        intent = self.classify('그거 아니고 옆에 거')
        self.assertEqual(select(toolbar(), intent, anchor=bold).identifier, 'italic')
        self.assertEqual(select(with_pointer(toolbar(), [90, 20]), intent, anchor=bold).identifier, 'italic')
        self.assertEqual(resolve(toolbar(), intent), (None, 'no_reference'))

    def test_named_button_question(self):
        intent = self.classify('굵게 하는 버튼이 어디야?')
        self.assertEqual(select(toolbar(), intent).identifier, 'bold')
        excerpt = toolbar()
        excerpt['complete'] = False
        self.assertEqual(select(excerpt, intent).identifier, 'bold')

    def test_explicit_writes_unchanged(self):
        form = with_pointer(expense_form(), [150, 210])
        target = select(form, self.classify('2번째 줄 금액 5000원으로 바꿔줘'))
        self.assertEqual((target.identifier, target.row), ('haejo-live-b-amount', 2))

    def test_field_alias_questions(self):
        form = category_form()
        for text in ('식비 칸 어디야?', '식비 입력란 어디야?', '식비칸 어디야?', '식비 금액 어디야?'):
            target = select(form, self.classify(text))
            self.assertEqual((target.identifier, target.row), ('food', 2), text)
            self.assertEqual(select(form, self.classify(text, final=False)).identifier, 'food', text)
        excerpt = category_form(complete=False)
        self.assertEqual(resolve(excerpt, self.classify('식비 칸 어디야?')), (None, 'incomplete_snapshot'))
        self.assertEqual(select(excerpt, self.classify('식비 금액 어디야?')).identifier, 'food')


def category_form(*, complete=True):
    return live([
        item(0, 'AXTextField', '교통비 금액', (100, 100, 120, 24), identifier='transport', binding=_hex(1)),
        item(1, 'AXTextField', '식비 금액', (100, 150, 120, 24), identifier='food', binding=_hex(2),
             value='18000'),
        item(2, 'AXTextField', '도서비 금액', (100, 200, 120, 24), identifier='books', binding=_hex(3)),
        item(3, 'AXButton', '제출', (240, 250, 60, 24), identifier='go', binding=_hex(4)),
    ], complete=complete)


class FieldAliasTests(unittest.TestCase):
    def test_korean_field_words_name_the_amount_field(self):
        for query in ('식비 칸', '식비칸', '식비 입력란', '식비 입력칸', ' 식비   칸 '):
            target = select(category_form(), Intent('locate', query))
            self.assertEqual((target.identifier, target.row, target.amount), ('food', 2, 18000), query)
        self.assertEqual(select(category_form(), Intent('hold', query='도서비 칸')).identifier, 'books')

    def test_alias_is_exact_on_the_stem(self):
        for query in ('식 칸', '식비비 칸', '비 칸', '교통 칸', '식비', '칸', '입력란', '식비 칸칸',
                      '금액 칸', '이 칸', '여기 칸', '옆 칸'):
            self.assertEqual(resolve(category_form(), Intent('locate', query))[0], None, query)

    def test_alias_only_targets_amount_text_fields(self):
        for role in ('AXStaticText', 'AXButton', 'AXComboBox'):
            form = category_form()
            form['items'][1]['role'] = role
            form['items'][1]['value'] = ''
            self.assertEqual(resolve(form, Intent('locate', '식비 칸')), (None, 'not_found'), role)

    def test_alias_requires_complete_snapshot(self):
        self.assertEqual(resolve(category_form(complete=False), Intent('locate', '식비 칸')),
                         (None, 'incomplete_snapshot'))
        self.assertEqual(resolve(category_form(complete=False), Intent('hold', query='식비 입력란')),
                         (None, 'incomplete_snapshot'))

    def test_alias_duplicates_or_literal_conflict_hold(self):
        duplicate = category_form()
        duplicate['items'].append(item(4, 'AXTextField', '식비 금액', (100, 300, 120, 24),
                                       identifier='food2', binding=_hex(5)))
        self.assertEqual(resolve(duplicate, Intent('locate', '식비 칸')), (None, 'ambiguous'))
        spaced = category_form()
        spaced['items'].append(item(4, 'AXTextField', '식비금액', (100, 300, 120, 24),
                                    identifier='food2', binding=_hex(5)))
        self.assertEqual(resolve(spaced, Intent('locate', '식비 칸')), (None, 'ambiguous'))
        literal = category_form()
        literal['items'].append(item(4, 'AXStaticText', '식비 칸', (10, 150, 80, 24)))
        self.assertEqual(resolve(literal, Intent('locate', '식비 칸')), (None, 'ambiguous'))
        literal_excerpt = copy.deepcopy(literal)
        literal_excerpt['complete'] = False
        self.assertEqual(resolve(literal_excerpt, Intent('locate', '식비 칸')), (None, 'ambiguous'))
        # A literal match with no alias candidate stays the plain exact match.
        only_literal = category_form()
        only_literal['items'][1]['label'] = '식대'
        only_literal['items'][1]['value'] = ''
        only_literal['items'].append(item(4, 'AXStaticText', '식비 칸', (10, 150, 80, 24)))
        self.assertEqual(select(only_literal, Intent('locate', '식비 칸')).index, 4)

    def test_alias_never_selects_a_write(self):
        for intent in (Intent('set_amount', query='식비 칸', amount=5),
                       Intent('set_amount', query='식비 입력란', amount=5),
                       Intent('submit', query='식비 칸')):
            self.assertIsNone(select(category_form(), intent), intent)
        self.assertEqual(select(category_form(), Intent('set_amount', query='식비 금액', amount=5)).identifier,
                         'food')

    def test_cross_turn_follow_up_needs_fresh_matching_anchor(self):
        anchor = select(category_form(), Intent('locate', '식비 칸'))
        below = CodedIntent('locate', 'down', relative=True)
        self.assertEqual(select(category_form(), below, anchor=anchor).identifier, 'books')
        changed = category_form()
        changed['items'][1]['value'] = '19000'
        changed['items'][1]['binding'] = _hex(22)
        self.assertEqual(resolve(changed, below, anchor=anchor), (None, 'anchor_unverified'))
        moved = category_form()
        moved['items'][1]['frame'] = [100, 160, 120, 24]
        self.assertEqual(resolve(moved, below, anchor=anchor), (None, 'anchor_unverified'))
        # Even a verified anchor from a lookup does not survive a correction into a write.
        self.assertEqual(resolve(category_form(), Intent('set_amount', amount=5, corrected=True),
                                 anchor=anchor), (None, 'row_required'))


class PunctuatedNameTests(unittest.TestCase):
    """Speech drops the punctuation of a name, so a label is also compared without it."""

    def screen(self, *labels, role='AXButton', complete=True):
        return live([item(n, role, label, (10, 10 + 40 * n, 80, 24)) for n, label in enumerate(labels)],
                    complete=complete)

    def find(self, text, snap, *, final=True):
        target, reason = resolve(snap, classify(text, final=final))
        return (target.label if target else None), reason

    def test_a_punctuated_label_is_found_by_its_name(self):
        for label, text in (('저장…', '저장… 어디야'), ('저장…', '저장 어디야'), ('저장...', '저장 버튼 어디야?'),
                            ('추가…', '추가 버튼 어디야'), ('계속할까요?', '계속할까요? 어디야')):
            for final in (True, False):
                with self.subTest(label=label, text=text, final=final):
                    self.assertEqual(self.find(text, self.screen(label, '도움말'), final=final),
                                     (label, 'located' if final else 'preview'))
        field = self.screen('이메일:', role='AXTextField')
        for text in ('이메일: 어디야', '이메일 어디야', '이메일 칸 어디야'):
            with self.subTest(text=text):
                self.assertEqual(self.find(text, field), ('이메일:', 'located'))
        self.assertEqual(self.find('식비 칸 어디야', self.screen('식비 금액:', role='AXTextField')),
                         ('식비 금액:', 'located'))
        self.assertEqual(self.find('더 보기 링크 어디야', self.screen('더 보기…', role='AXLink')),
                         ('더 보기…', 'located'))

    def test_names_apart_only_by_punctuation_are_ambiguous_when_said_with_it(self):
        both = self.screen('내보내기', '내보내기…')
        for text in ('내보내기… 어디야?', '내보내기... 버튼 찾아줘'):
            for final in (True, False):
                with self.subTest(text=text, final=final):
                    self.assertEqual(self.find(text, both, final=final), (None, 'ambiguous'))
        self.assertEqual(self.find('내보내기 어디야?', both), ('내보내기', 'located'))
        self.assertEqual(self.find('내보내기 어디야?', self.screen('내보내기…', '내보내기:')), (None, 'ambiguous'))
        self.assertEqual(self.find('저장, 어디야?', self.screen('저장', '취소')), ('저장', 'located'))

    def test_a_partial_read_only_takes_the_exact_name(self):
        self.assertEqual(self.find('저장 어디야', self.screen('저장…', complete=False)), (None, 'incomplete_snapshot'))
        self.assertEqual(self.find('저장, 어디야', self.screen('저장', complete=False)), ('저장', 'located'))

    def test_a_punctuated_credential_field_stays_private(self):
        self.assertEqual(self.find('비밀번호 어디야', self.screen('비밀번호:', role='AXTextField')),
                         (None, 'private_field'))

    def test_writes_never_take_a_label_without_its_punctuation(self):
        form = live([amount_field(0, 100, 'a', label='식비 금액:'), amount_field(1, 150, 'b', label='책 금액')])
        self.assertEqual(resolve(form, Intent('set_amount', query='식비 금액', amount=5)), (None, 'row_required'))


class CandidateTests(unittest.TestCase):
    def test_candidate_is_frozen(self):
        target = select(toolbar(), Intent('locate', 'Bold'))
        self.assertIsInstance(target, Candidate)
        with self.assertRaises(Exception):
            target.index = 3  # type: ignore[misc]


if __name__ == '__main__':
    unittest.main()
