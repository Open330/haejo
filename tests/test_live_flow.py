"""Saved-Flow fast path for Haejo Live: read-only validation, temp stores only."""

import copy
import dataclasses
import hashlib
import json
import os
import tempfile
import unittest

from haejo import live_flow
from haejo.contract import ContextBinding, Destination, Resource, SafetyContract
from haejo.flow import Flow, Postcondition, Selector, Step, pin_params
from haejo.live_flow import LiveFlowProposal, live_names, prepare
from haejo.store import FlowStore

EPOCH = 'a' * 32
BUNDLE = 'com.apple.Safari'
NAME = '식비수정'
IDENT = 'haejo-live-meal-amount'


def _hex(n):
    return hashlib.sha256(str(n).encode()).hexdigest()


def item(index, role, label, frame, *, identifier='', enabled=True, binding='', value=''):
    return {'index': index, 'role': role, 'label': label, 'identifier': identifier,
            'frame': list(frame), 'focused': False, 'enabled': enabled, 'binding': binding,
            'value': value}


def amount_field(index, y, key, value='1000', **extra):
    return item(index, 'AXTextField', extra.pop('label', '금액'), (100, y, 120, 24),
                identifier=f'haejo-live-{key}-amount', binding=extra.pop('binding', _hex(index)),
                value=value, **extra)


def live(items, *, complete=True):
    return {'epoch': EPOCH, 'pid': 4242, 'window_id': 77, 'window_frame': [0, 0, 800, 600],
            'complete': complete, 'items': items}


def expense_snapshot(**meal):
    """Same shape the /expense fixture page shows: taxi, meal, hotel rows."""
    return live([amount_field(1, 100, 'taxi'), amount_field(2, 150, 'meal', **meal),
                 item(3, 'AXButton', '제출', (240, 150, 60, 24),
                      identifier='haejo-live-meal-submit', binding=_hex(3)),
                 amount_field(4, 200, 'hotel')])


def flow_json(value='12000', ident=IDENT, name=NAME, target=BUNDLE):
    return {
        'schema': 2, 'name': name, 'target': target,
        'intents': ['식비수정 플로우 실행해 줘'],
        'steps': [{
            'action': 'set_value',
            'selector': {'role': 'AXTextField', 'identifier': ident},
            'params': {'value': value},
            'intent_text': '식비 금액 수정',
            'safety': {'effects': ['write_ephemeral'], 'data_classes': ['none'],
                       'resource': {'object_type': 'expense amount', 'scope': 'entry'},
                       'destination': {'kind': 'same_app'}, 'reversibility': 'reversible'},
            'binding': {'bundle_id': target, 'role': 'AXTextField', 'identifier': ident,
                        'operation': 'set_value', 'params_digest': pin_params({'value': value})},
            'postcondition': {'field': {'role': 'AXTextField', 'identifier': ident},
                              'attribute': 'Value', 'equals': value},
        }],
    }


class Store(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self._tmp.name, 'flows')
        os.mkdir(self.dir, 0o700)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, data, name=NAME, *, raw=None, mode=0o600):
        path = os.path.join(self.dir, name + '.json')
        body = raw if raw is not None else json.dumps(data, ensure_ascii=False, indent=2).encode()
        with open(path, 'wb') as f:
            f.write(body)
        os.chmod(path, mode)
        return path

    def prep(self, name=NAME, bundle=BUNDLE, snapshot=None):
        return prepare(name, bundle, expense_snapshot() if snapshot is None else snapshot,
                       directory=self.dir)

    def refused(self, data=None, **kw):
        if data is not None:
            self.write(data)
        self.assertIsNone(self.prep(**kw))


class AcceptTests(Store):
    def test_valid_flow_yields_immutable_redacted_proposal(self):
        path = self.write(flow_json())
        got = self.prep()
        self.assertIsInstance(got, LiveFlowProposal)
        self.assertEqual((got.name, got.identifier, got.row, got.amount), (NAME, IDENT, 2, 12000))
        with open(path, 'rb') as f:
            self.assertEqual(got.fingerprint, hashlib.sha256(f.read()).hexdigest())
        self.assertNotIn(IDENT, repr(got))
        self.assertNotIn('12000', repr(got) + str(got))
        self.assertNotIn(NAME, repr(got))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            got.amount = 1  # type: ignore[misc]

    def test_flowstore_saved_flow_round_trips(self):
        step = Step(action='set_value', selector=Selector(role='AXTextField', identifier=IDENT),
                    params={'value': '12000'},
                    safety=SafetyContract(effects=['write_ephemeral'], reversibility='reversible',
                                          resource=Resource(object_type='expense amount', scope='entry'),
                                          destination=Destination(kind='same_app')),
                    binding=ContextBinding(bundle_id=BUNDLE, role='AXTextField', identifier=IDENT,
                                           operation='set_value',
                                           params_digest=pin_params({'value': '12000'})),
                    postcondition=Postcondition(field=Selector(role='AXTextField', identifier=IDENT),
                                                attribute='Value', equals='12000'))
        FlowStore(self.dir).save(Flow(name=NAME, target=BUNDLE, steps=[step]))
        got = self.prep()
        self.assertIsNotNone(got)
        self.assertEqual((got.row, got.amount), (2, 12000))

    def test_fresh_prepare_is_equal_and_edit_changes_fingerprint(self):
        self.write(flow_json())
        first, second = self.prep(), self.prep()
        self.assertEqual(first, second)
        self.write(flow_json(value='13000'))
        changed = self.prep()
        self.assertNotEqual(changed, first)
        self.assertNotEqual(changed.fingerprint, first.fingerprint)

    def test_row_derived_from_identifier(self):
        self.write(flow_json(ident='haejo-live-hotel-amount'))
        self.assertEqual(self.prep().row, 3)

    def test_prepare_writes_nothing(self):
        self.write(flow_json())
        before = sorted(os.listdir(self.dir)), os.stat(self.dir).st_mtime_ns
        self.prep()
        self.prep(bundle='com.other.App')
        self.assertEqual(before, (sorted(os.listdir(self.dir)), os.stat(self.dir).st_mtime_ns))

    def test_korean_classifier_feeds_exact_name(self):
        from haejo.live_intent import classify
        self.write(flow_json())
        intent = classify('식비수정 플로우 실행해 줘', flows=live_names(directory=self.dir))
        self.assertEqual((intent.kind, intent.flow_name), ('flow', NAME))
        self.assertIsNotNone(self.prep(name=intent.flow_name))


class NameTests(Store):
    def test_absent_store_is_empty_and_not_created(self):
        missing = os.path.join(self._tmp.name, 'nope', 'flows')
        self.assertEqual(live_names(directory=missing), ())
        self.assertIsNone(prepare(NAME, BUNDLE, expense_snapshot(), directory=missing))
        self.assertFalse(os.path.lexists(os.path.dirname(missing)))

    def test_lists_only_safe_unique_names_without_loading(self):
        self.write({}, raw=b'not json at all')                 # names only: not parsed
        self.write({}, 'lunch', raw=b'{}')
        self.write({}, 'Lunch', raw=b'{}')                      # case collision
        self.write({}, 'bad name', raw=b'{}')
        self.write({}, 'shared', raw=b'{}', mode=0o666)
        self.write({}, 'empty', raw=b'')
        os.symlink(os.path.join(self.dir, NAME + '.json'), os.path.join(self.dir, 'link.json'))
        with open(os.path.join(self.dir, 'notes.txt'), 'w') as f:
            f.write('x')
        # On a case-insensitive volume the second write reused 'lunch.json'.
        twins = {n for n in os.listdir(self.dir) if n.lower() == 'lunch.json'}
        expected = (('lunch', NAME) if twins == {'lunch.json'} else (NAME,))
        self.assertEqual(live_names(directory=self.dir), expected)

    def test_symlinked_store_refused(self):
        self.write(flow_json())
        link = os.path.join(self._tmp.name, 'alias')
        os.symlink(self.dir, link)
        self.assertEqual(live_names(directory=link), ())
        self.assertIsNone(prepare(NAME, BUNDLE, expense_snapshot(), directory=link))

    def test_shared_writable_store_refused(self):
        self.write(flow_json())
        os.chmod(self.dir, 0o777)
        self.assertEqual(live_names(directory=self.dir), ())
        self.refused()


class FileRefusalTests(Store):
    def test_bad_requests(self):
        self.write(flow_json())
        for name in ('', '식비 수정', '../식비수정', '식비수정.json', 'x' * 41, None):
            self.assertIsNone(self.prep(name=name), name)
        import unicodedata
        self.assertIsNone(self.prep(name=unicodedata.normalize('NFD', NAME)))  # not exact
        for bundle in ('com.other.App', '', 'com apple', None, 'x' * 256):
            self.assertIsNone(self.prep(bundle=bundle), bundle)
        self.assertIsNone(self.prep(name='없음'))

    def test_unsafe_files(self):
        target = self.write(flow_json(), 'real')
        os.symlink(target, os.path.join(self.dir, NAME + '.json'))
        self.refused()
        os.unlink(os.path.join(self.dir, NAME + '.json'))
        os.link(target, os.path.join(self.dir, NAME + '.json'))
        self.refused()                                      # hard link
        os.unlink(os.path.join(self.dir, NAME + '.json'))
        self.write(flow_json(), mode=0o620)
        self.refused()
        self.write(None, raw=json.dumps(flow_json()).encode() + b' ' * live_flow.MAX_FLOW_BYTES)
        self.refused()
        self.write(None, raw=b'\xef\xbb\xbf' + json.dumps(flow_json()).encode())
        self.refused()
        self.write(None, raw=b'\xff\xfe')
        self.refused()

    def test_case_folded_twin_refused(self):
        self.write(flow_json(name='Meal'), 'Meal')
        self.assertIsNotNone(prepare('Meal', BUNDLE, expense_snapshot(), directory=self.dir))
        self.write(flow_json(name='meal'), 'meal')
        if len({n.lower() for n in os.listdir(self.dir)}) == 2:  # case-sensitive volume
            self.assertIsNone(prepare('Meal', BUNDLE, expense_snapshot(), directory=self.dir))


def _mutate(path, value):
    data = flow_json()
    *parents, last = path
    node = data
    for key in parents:
        node = node[key]
    if value is _DELETE:
        del node[last]
    else:
        node[last] = value
    return data


_DELETE = object()
STEP = ('steps', 0)


class FlowRefusalTests(Store):
    def assert_refused(self, data, label):
        self.write(data)
        self.assertIsNone(self.prep(), label)

    def test_baseline_is_accepted(self):
        self.write(flow_json())
        self.assertIsNotNone(self.prep())

    def test_top_level(self):
        cases = {
            'schema 3': (('schema',), 3), 'schema 5': (('schema',), 5),
            'schema missing': (('schema',), _DELETE), 'schema bool': (('schema',), True),
            'name mismatch': (('name',), '점심수정'), 'target mismatch': (('target',), 'com.other.App'),
            'window': (('window',), {'title': 'Expense'}), 'params': (('params',), {'amount': '1'}),
            'literal': (('literal_params',), {}), 'defaults': (('safety_defaults',), {}),
            'approvals': (('approvals',), {'0': True}), 'warnings': (('warnings',), []),
            'two steps': (('steps',), flow_json()['steps'] * 2), 'no steps': (('steps',), []),
        }
        for label, (path, value) in cases.items():
            self.assert_refused(_mutate(path, value), label)

    def test_step_shape(self):
        cases = {
            'click': ('action', 'click'), 'type_text': ('action', 'type_text'),
            'decide': ('action', 'decide'), 'visual': ('action', 'visual'),
            'input_method': ('params', {'value': '12000', 'input_method': 'paste'}),
            'for_each': ('for_each', '{{amount}}'), 'captures': ('captures', [{'name': 'x'}]),
            'skip_if': ('skip_if', {'contains': 'x'}), 'expect': ('expect', '12000'),
            'unverified': ('unverified_ok', True), 'submit': ('is_submit', True),
            'sensitive': ('into_sensitive_field', True), 'not enabled': ('require_enabled', False),
            'answers': ('answers', True), 'risk class': ('risk_class', 'confirm'),
            'on_uncertain': ('on_uncertain', ['dialog']), 'ready': ('ready_when', {}),
            'approved': ('approved', True), 'warning': ('warnings', ['x']),
            'compact': ('set_value', '12000'), 'no safety': ('safety', _DELETE),
            'no binding': ('binding', _DELETE), 'no post': ('postcondition', _DELETE),
            'wait': ('until', {'contains': 'x'}),
        }
        for label, (key, value) in cases.items():
            self.assert_refused(_mutate((*STEP, key), value), label)

    def test_value_must_be_canonical_positive_digits(self):
        for value in ('0', '012000', '12,000', '12000.5', '-5', '1' * 13, '', ' 12000',
                      '{{amount}}', '１２０００'):
            self.assert_refused(flow_json(value=value), value)

    def test_template_anywhere_in_step(self):
        data = flow_json()
        data['steps'][0]['intent_text'] = '{{who}}'
        self.assert_refused(data, 'template')

    def test_selector(self):
        for key, value in (('title', '금액'), ('desc', 'x'), ('value', '1'), ('ancestor', 'x'),
                           ('allow_nth', 0), ('placeholder', 'x'), ('near', 'x'),
                           ('click_ancestor', 'AXRow'), ('subrole', 'AXSearchField'),
                           ('identifier', [IDENT]), ('identifier', '_NS:12'),
                           ('identifier', IDENT + ';value:1'), ('identifier', ' ' + IDENT),
                           ('role', 'TextField'), ('role', 'AXButton'), ('role', _DELETE),
                           ('identifier', _DELETE)):
            self.assert_refused(_mutate((*STEP, 'selector', key), value), f'selector {key}')

    def test_safety_contract(self):
        cases = {
            'persistent': ('effects', ['write_persistent']), 'financial': ('effects', ['financial']),
            'two effects': ('effects', ['write_ephemeral', 'transmit']), 'none': ('effects', []),
            'unknown effect': ('effects', ['teleport']), 'data': ('data_classes', ['financial']),
            'unknowns': ('unknowns', ['destination']), 'irreversible': ('reversibility', 'irreversible'),
            'rev unknown': ('reversibility', _DELETE), 'commit': ('commit_point', True),
            'scope': ('resource', {'scope': 'collection'}), 'scope unknown': ('resource', _DELETE),
            'third party': ('destination', {'kind': 'third_party', 'identity': 'x@y'}),
            'resource extra': ('resource', {'scope': 'entry', 'evil': 1}),
            'bad evidence': ('evidence', [{'source': 'ui_content', 'field': 'f', 'value': 'v', 'x': 1}]),
            'misplaced': ('postcondition', {}),
        }
        for label, (key, value) in cases.items():
            self.assert_refused(_mutate((*STEP, 'safety', key), value), label)

    def test_user_intent_evidence_does_not_change_outcome(self):
        data = flow_json()
        data['steps'][0]['safety']['evidence'] = [
            {'source': 'user_intent', 'field': 'asked', 'value': '식비 수정'}]
        self.write(data)
        self.assertIsNotNone(self.prep())

    def test_binding(self):
        cases = {
            'digest wrong': ('params_digest', pin_params({'value': '1'})),
            'digest missing': ('params_digest', _DELETE), 'bundle': ('bundle_id', 'com.other.App'),
            'bundle missing': ('bundle_id', _DELETE), 'op': ('operation', 'click'),
            'op missing': ('operation', _DELETE), 'role': ('role', 'AXButton'),
            'identifier': ('identifier', 'haejo-live-taxi-amount'), 'id missing': ('identifier', _DELETE),
            'team': ('team_id', 'ABCDE12345'), 'resource': ('resource_identity', 'x'),
            'destination': ('destination_identity', 'x'), 'count': ('selection_count', 1),
            'title': ('title', '금액'), 'fingerprint': ('label_fingerprint', 'abcd'),
            'witness': ('resource_identity_from', {'identifier': 'x'}),
            'policy': ('policy_version', 2), 'unknown': ('approved', True),
        }
        for label, (key, value) in cases.items():
            self.assert_refused(_mutate((*STEP, 'binding', key), value), label)

    def test_postcondition(self):
        cases = {
            'equals other': ('equals', '1'), 'equals missing': ('equals', _DELETE),
            'attribute': ('attribute', 'Title'), 'attribute missing': ('attribute', _DELETE),
            'contains': ('contains', '12000'), 'absent': ('absent', 'x'),
            'all_of': ('all_of', [{'contains': 'x'}]), 'exists': ('exists', True),
            'field missing': ('field', _DELETE),
            'field other': ('field', {'role': 'AXTextField', 'identifier': 'haejo-live-taxi-amount'}),
            'field title': ('field', {'identifier': IDENT, 'title': '금액'}),
        }
        for label, (key, value) in cases.items():
            self.assert_refused(_mutate((*STEP, 'postcondition', key), value), label)

    def test_duplicate_keys_and_constants(self):
        text = json.dumps(flow_json(), ensure_ascii=False)
        dup = text.replace('"schema": 2', '"schema": 2, "schema": 2', 1)
        self.write(None, raw=dup.encode())
        self.refused()
        dup_step = text.replace('"action": "set_value"', '"action": "click", "action": "set_value"', 1)
        self.write(None, raw=dup_step.encode())
        self.refused()
        nan = text.replace('"schema": 2', '"schema": 2, "x": NaN', 1)
        self.write(None, raw=nan.encode())
        self.refused()


class SnapshotRefusalTests(Store):
    def setUp(self):
        super().setUp()
        self.write(flow_json())

    def test_unusable_targets(self):
        cases = {
            'incomplete': live(expense_snapshot()['items'], complete=False),
            'disabled': expense_snapshot(enabled=False),
            'unbound': expense_snapshot(binding=''),
            'not amount label': expense_snapshot(label='메모'),
            'malformed': {**expense_snapshot(), 'extra': 1},
            'not a dict': [],
            'missing': live([amount_field(1, 100, 'taxi')]),
        }
        for label, snapshot in cases.items():
            self.assertIsNone(self.prep(snapshot=snapshot), label)

    def test_duplicate_identifier(self):
        snap = expense_snapshot()
        snap['items'].append(amount_field(9, 300, 'meal'))
        self.assertIsNone(self.prep(snapshot=snap))
        other = expense_snapshot()
        other['items'].append(item(9, 'AXStaticText', '식비', (0, 400, 10, 10), identifier=IDENT))
        self.assertIsNone(self.prep(snapshot=other))

    def test_ambiguous_rows(self):
        snap = expense_snapshot()
        snap['items'].append(amount_field(9, 152, 'other'))
        self.assertIsNone(self.prep(snapshot=snap))

    def test_offscreen_field(self):
        snap = live([amount_field(1, 100, 'taxi'), amount_field(2, 900, 'meal')])
        self.assertIsNone(self.prep(snapshot=snap))


if __name__ == '__main__':
    unittest.main()
