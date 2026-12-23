"""The reviewed-run receipt is independent of human CLI output."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from haejo import cli
from haejo.command_help import calculator_example
from haejo.execution_summary import RunOutcomeState
from haejo.flow import ReplayResult
from tests.test_flow_safety_defaults import Calculator


@unittest.skipUnless(os.name == 'posix', 'private run receipts require POSIX descriptors')
class FlowRunReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.flow = self.root / 'flow.json'
        self.output = self.root / 'receipt.json'
        self.example = calculator_example()
        self.example['steps'][-1]['intent_text'] = 'PRIVATE_NARRATION_SENTINEL'
        self.seed(self.example)

    def seed(self, recipe):
        self.flow.write_text(json.dumps(recipe), encoding='utf-8')
        self.digest = hashlib.sha256(self.flow.read_bytes()).hexdigest()

    def run_cli(self, app=None, *, flags=None, approval=None, gate=None):
        app = Calculator() if app is None else app
        if flags is None:
            flags = ['--flow-sha256', self.digest, '--receipt', str(self.output)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.object(cli, '_make_driver', return_value=app) as driver,
              patch.object(cli, '_indicator_for', return_value=nullcontext()),
              patch('haejo.menu_approval.enabled', return_value=approval is not None),
              patch('haejo.menu_approval.plan', return_value=({}, [], approval)),
              patch('haejo.menu_approval.finish'),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            if gate is None:
                code = cli._dispatch_command('run', [str(self.flow), *flags])
            else:
                with patch.object(cli, '_confirmer', return_value=lambda _: gate), \
                        patch('haejo.agent.Agent.authorize',
                              autospec=True, side_effect=lambda _, _flow, ask:
                              ({}, []) if ask('test') else ({}, ['refused'])):
                    code = cli._dispatch_command('run', [str(self.flow), *flags])
        return code, stdout.getvalue(), stderr.getvalue(), driver

    def receipt(self, outcome, effect, reason, step=None):
        expected = {'schema': 1, 'flow_sha256': self.digest, 'outcome': outcome,
                    'effect': effect, 'reason': reason}
        if step is not None:
            expected['step_index'] = step
        self.assertEqual(expected, json.loads(self.output.read_bytes()))
        self.assertEqual(0o600, stat.S_IMODE(self.output.stat().st_mode))

    def test_verified_run_preserves_human_output_and_keeps_receipt_content_free(self):
        no_receipt = self.run_cli(flags=['--flow-sha256', self.digest])
        self.assertFalse(self.output.exists())
        legacy = self.run_cli(flags=[])
        flagged = self.run_cli()
        self.assertEqual((0, no_receipt[1], no_receipt[2]), flagged[:3])
        self.assertEqual(legacy[:3], flagged[:3])
        self.assertIn('408', flagged[1])
        self.assertIn('PRIVATE_NARRATION_SENTINEL', flagged[1])
        self.assertNotIn(b'PRIVATE_NARRATION_SENTINEL', self.output.read_bytes())
        self.receipt('verified', 'verified', 'verification_observed')

    def test_successful_unchecked_tail_does_not_inherit_earlier_verification(self):
        self.example['steps'].append({'click': 'One', 'unverified_ok': True})
        self.seed(self.example)
        app = Calculator()
        self.assertEqual(0, self.run_cli(app)[0])
        self.assertEqual('4081', app.value)
        self.receipt('completed_unchecked', 'dispatched', 'verification_missing')

    def test_a_sent_click_declared_read_is_never_not_started(self):
        # Nothing checks a declared effect against the control: only the sent
        # event tells whether a retry could repeat the input.
        self.example['safety_defaults']['effects'] = ['read']
        self.example['steps'] = [
            {'action': 'click', 'selector': {'identifier': 'One'}, 'postcondition': {'equals': '1'}},
            {'action': 'click', 'selector': {'identifier': 'Missing'}, 'postcondition': {'equals': '9'}}]
        self.seed(self.example)
        app = Calculator()
        self.assertEqual(1, self.run_cli(app)[0])
        self.assertEqual((1, '1'), (len(app.calls), app.value))
        self.receipt('dispatched_unknown', 'dispatched', 'dispatch_uncertain', 1)

    def test_a_read_action_before_a_stop_sent_no_input(self):
        result = ReplayResult()
        result.events.append({'state': 'confirmed', 'effects': ['read'], 'action': {'name': 'read'}})
        result.record(status='ok', step=0, action='read', verified='already_true')
        result.record(status='error', step=1, action='click', error='target_missing')
        with patch('haejo.flow.replay', return_value=result):
            self.run_cli()
        self.receipt('not_started', 'not_started', 'run_stopped', 1)

    def test_a_read_verifies_only_what_it_observed_without_input(self):
        def outcome(row, *, clicked=False):
            result = ReplayResult()
            if clicked:
                result.events.append({'state': 'dispatched', 'effects': ['read'], 'action': {'name': 'click'}})
                result.record(status='ok', step=0, action='click', verified=None)
            result.events.append({'state': 'confirmed', 'effects': ['read'], 'action': {'name': 'read'}})
            result.record(status='ok', step=1, action='read', **row)
            result.record(status='done', steps=2)
            state = RunOutcomeState()
            state.observe(result)
            return state.snapshot()['outcome']

        for row in ({'verified': 'already_true'}, {'captured': '408'}, {'result': '408'}):
            with self.subTest(row=row):
                self.assertEqual('verified', outcome({'verified': None, **row}))
                self.assertEqual('completed_unchecked', outcome({'verified': None, **row}, clicked=True))
        self.assertEqual('completed_unchecked', outcome({'verified': None}))

    def test_real_replay_never_verifies_input_from_what_was_already_there(self):
        from haejo.flow import Flow, replay
        shown = {'role': 'ScrollArea', 'identifier': 'StandardInputView'}
        contract = {'reversibility': 'reversible', 'resource': {'object_type': 'value', 'scope': 'item'}}

        class App(Calculator):
            tree_tail = '\n  9 CheckBox  Identifier: agree, Value: true'

            @property
            def tree(self):
                return super().tree + self.tree_tail

            def act(self, obs_id, target, action, **kwargs):
                return {'type': 'acted'} if action['name'] == 'read' else super().act(obs_id, target, action, **kwargs)

        def read(**fields):
            return {'action': 'read', 'selector': shown, 'safety': {**contract, 'effects': ['read']}, **fields}

        def click(**fields):
            return {'action': 'click', 'selector': {'identifier': 'One'},
                    'safety': {**contract, 'effects': ['write_ephemeral']}, **fields}

        def capture(field, **fields):
            return [{'name': 'v', 'field': field, **fields}]

        rows = {'role': 'Row', 'ancestor': 'Calculator'}
        cases = {
            'visible expect on the click': ([click(expect='StandardInputView')], 'completed_unchecked'),
            'visible expect on a later read': ([click(), read(expect='StandardInputView')], 'completed_unchecked'),
            'redaction of a value inside already_true': (
                [click(postcondition={'contains': 'Calculator'}),
                 read(captures=capture({'identifier': 'agree'}, sensitive=True))], 'completed_unchecked'),
            'new expect on the click': ([click(expect='Value: 1')], 'verified'),
            'visible expect on a read alone': ([read(expect='StandardInputView')], 'verified'),
            'empty list without a check': (
                [read(captures=capture(rows, many=True, empty_ok=True))], 'completed_unchecked'),
            'empty list with a check': (
                [read(captures=capture(rows, many=True, empty_ok=True),
                      postcondition={'contains': 'Calculator'})], 'verified'),
        }
        for name, (steps, expected) in cases.items():
            with self.subTest(name):
                result = replay(App(), Flow.from_json(json.dumps(
                    {'schema': 4, 'name': 'x', 'target': 'com.apple.calculator', 'steps': steps})))
                self.assertTrue(result.ok, result.log)
                state = RunOutcomeState()
                state.observe(result)
                self.assertEqual(expected, state.snapshot()['outcome'], result.log)

    def test_trailing_wait_does_not_verify_an_unchecked_edit(self):
        result = ReplayResult()
        result.events.append({'state': 'dispatched', 'effects': ['write_persistent'],
                              'action': {'name': 'click'}})
        result.record(status='ok', step=0, action='click', verified=None)
        result.record(status='ok', step=1, action='wait_until', effect='none')
        result.record(status='done', steps=2)
        with patch('haejo.flow.replay', return_value=result):
            self.assertEqual(0, self.run_cli()[0])
        self.receipt('completed_unchecked', 'dispatched', 'verification_missing')

    def test_approval_pending_refused_and_approved(self):
        for gate, code, outcome in [('approval_pending', 4, 'approval_pending'),
                                    ('approval_denied', 1, 'approval_refused')]:
            with self.subTest(gate=gate):
                app = Calculator()
                self.assertEqual(code, self.run_cli(app, approval={'type': gate})[0])
                self.assertEqual([], app.calls)
                self.receipt(outcome, 'not_started', outcome)
                self.output.unlink()
        self.assertEqual(1, self.run_cli(gate=False)[0])
        self.receipt('approval_refused', 'not_started', 'approval_refused')
        self.output.unlink()
        self.assertEqual(0, self.run_cli(gate=True)[0])
        self.receipt('verified', 'verified', 'verification_observed')

    def test_lost_dispatch_reply_and_approval_after_effectful_prefix(self):
        class Lost(Calculator):
            def act(self, *args, **kwargs):
                super().act(*args, **kwargs)
                return {'type': 'error', 'error': 'lost_reply', 'effect': 'unknown'}

        app = Lost()
        self.assertEqual(1, self.run_cli(app)[0])
        self.assertEqual(1, len(app.calls))
        self.receipt('dispatched_unknown', 'unknown', 'dispatch_uncertain', 2)
        self.output.unlink()
        prefix = ReplayResult()
        prefix.events.append({'state': 'dispatched', 'effects': ['write_ephemeral']})
        prefix.record(status='gated', step=2, gate='approval_denied', action_effect='not_started')
        with patch('haejo.flow.replay', return_value=prefix):
            self.assertEqual(1, self.run_cli()[0])
        self.receipt('approval_refused', 'dispatched', 'approval_refused', 2)

    def test_invalid_or_stale_flow_stops_without_starting_driver(self):
        self.flow.write_text('{}', encoding='utf-8')
        result = self.run_cli()
        self.assertEqual(2, result[0])
        result[3].assert_not_called()
        self.receipt('not_started', 'not_started', 'flow_changed')
        self.output.unlink()
        self.digest = hashlib.sha256(self.flow.read_bytes()).hexdigest()
        result = self.run_cli()
        self.assertEqual(2, result[0])
        result[3].assert_not_called()
        self.receipt('not_started', 'not_started', 'invalid_flow')

    def test_missing_engine_evidence_stays_unknown(self):
        with patch.object(cli, '_run_flow', return_value=0):
            self.assertEqual(0, self.run_cli()[0])
        self.receipt('unknown', 'unknown', 'evidence_missing')

    def test_path_must_be_new_absolute_and_in_canonical_private_parent(self):
        public = self.root / 'public'
        public.mkdir(mode=0o755)
        public.chmod(0o755)
        existing = self.root / 'existing.json'
        existing.write_bytes(b'keep')
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        dangling = self.root / 'dangling.json'
        dangling.symlink_to(self.root / 'missing.json')
        for path in ('relative.json', '/', str(self.root / 'missing' / 'report.json'),
                     str(existing), str(dangling), str(public / 'out.json'), str(alias / 'out.json')):
            with self.subTest(path=path):
                code, stdout, stderr, driver = self.run_cli(
                    flags=['--flow-sha256', self.digest, '--receipt', path])
                self.assertEqual((2, ''), (code, stdout))
                self.assertIn('invalid_run_receipt', stderr)
                driver.assert_not_called()
        self.assertEqual(b'keep', existing.read_bytes())
        self.assertFalse((self.root / 'out.json').exists())
        code, _, _, driver = self.run_cli(flags=['--receipt', str(self.output)])
        self.assertEqual(2, code)
        driver.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_destination_created_after_validation_is_never_overwritten(self):
        app = Calculator()
        act = app.act

        def create_during_run(*args, **kwargs):
            self.output.write_bytes(b'keep')
            return act(*args, **kwargs)

        app.act = create_during_run
        code, stdout, stderr, _ = self.run_cli(app)
        self.assertEqual(0, code)
        self.assertIn('408', stdout)
        self.assertIn('run_receipt_write_failed', stderr)
        self.assertEqual(b'keep', self.output.read_bytes())
        self.assertEqual([], list(self.root.glob('.haejo-receipt-*')))


@unittest.skipUnless(os.name == 'posix', 'private run receipts require POSIX descriptors')
class NamedReplayReceiptTests(unittest.TestCase):
    """`replay <name> --receipt` reports the resolved recipe's identity and outcome."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.store = self.root / 'flows'
        self.store.mkdir()
        self.output = self.root / 'receipt.json'
        self.example = calculator_example()
        self.example['name'] = 'saved_calc'
        self.example['steps'][-1]['intent_text'] = 'PRIVATE_NARRATION_SENTINEL'
        self.save('saved_calc', self.example)

    def save(self, name, recipe):
        (self.store / (name + '.json')).write_text(json.dumps(recipe), encoding='utf-8')

    @staticmethod
    def identity(flow):
        return hashlib.sha256(flow.to_json(compact=True).encode('utf-8', errors='backslashreplace')).hexdigest()

    def replay(self, args, app=None, *, approval=None, result=None):
        app = Calculator() if app is None else app
        stdout, stderr = io.StringIO(), io.StringIO()
        replayed = (patch('haejo.flow.replay', return_value=result) if result is not None else nullcontext())
        with (patch.object(cli, '_make_driver', return_value=app) as driver,
              patch.object(cli, '_indicator_for', return_value=nullcontext()),
              patch('haejo.store.default_directory', return_value=str(self.store)),
              patch('haejo.store.builtin_directory', return_value=None),
              patch('haejo.menu_approval.enabled', return_value=approval is not None),
              patch('haejo.menu_approval.plan', return_value=({}, [], approval)),
              patch('haejo.menu_approval.finish'),
              replayed, redirect_stdout(stdout), redirect_stderr(stderr)):
            code = cli._dispatch_command('replay', list(args))
        return code, stdout.getvalue(), stderr.getvalue(), driver

    def receipt(self):
        body = json.loads(self.output.read_bytes())
        self.assertEqual(0o600, stat.S_IMODE(self.output.stat().st_mode))
        return body

    def flagged(self, *extra):
        return ['saved_calc', '--helper', *extra, '--receipt', str(self.output)]

    def test_flag_keeps_output_and_reports_recipe_identity_without_content(self):
        from haejo.flow import Flow
        plain = self.replay(['saved_calc', '--helper'])
        self.assertFalse(self.output.exists())
        flagged = self.replay(self.flagged())
        self.assertEqual(plain[:3], flagged[:3])
        self.assertIn('408', flagged[1])
        body = self.receipt()
        expected = self.identity(Flow.from_json((self.store / 'saved_calc.json').read_text()))
        self.assertEqual({'schema': 1, 'kind': 'named_replay', 'recipe_identity': 'flow_ir_compact_json_v1',
                          'recipe_sha256': expected, 'outcome': 'verified', 'effect': 'verified',
                          'reason': 'verification_observed'}, body)
        self.assertNotEqual(hashlib.sha256((self.store / 'saved_calc.json').read_bytes()).hexdigest(),
                            body['recipe_sha256'], 'recipe identity is not the raw file digest')
        raw = self.output.read_bytes()
        for private in (b'PRIVATE_NARRATION_SENTINEL', b'408', str(self.store).encode()):
            self.assertNotIn(private, raw)

    def test_identity_ignores_supplied_values_and_survives_a_bind_failure(self):
        recipe = dict(self.example, name='with_values', params={'note': 'default'})
        self.save('with_values', recipe)
        done = ReplayResult(); done.record(status='done', steps=0)
        seen = []
        for value in ('one', 'two'):
            self.output.unlink(missing_ok=True)
            code = self.replay(['with_values', '--helper', '-p', 'note=' + value,
                                '--receipt', str(self.output)], result=done)[0]
            self.assertEqual(0, code)
            seen.append(self.receipt()['recipe_sha256'])
        self.assertEqual(seen[0], seen[1])
        self.output.unlink()
        required = dict(self.example, name='needs_value', params={'note': None})
        self.save('needs_value', required)
        code, _, _, driver = self.replay(['needs_value', '--helper', '--receipt', str(self.output)])
        self.assertEqual(2, code)
        driver.assert_not_called()
        body = self.receipt()
        from haejo.flow import Flow
        self.assertEqual(('not_started', 'invalid_parameters',
                          self.identity(Flow.from_json(json.dumps(required)))),
                         (body['outcome'], body['reason'], body['recipe_sha256']))

    def test_derived_order_is_part_of_the_identity(self):
        from haejo.execution_summary import ReviewedRunReceipt
        from haejo.flow import Flow
        digests = []
        for order in (('x', 'y'), ('y', 'x')):
            recipe = dict(self.example, derived={name: '1 + 1' for name in order})
            receipt = ReviewedRunReceipt(str(self.root / ('r-' + ''.join(order) + '.json')), None, named=True)
            try:
                receipt.identify_recipe(Flow.from_json(json.dumps(recipe)))
            finally:
                receipt.close()
            digests.append(receipt.recipe_sha256)
        self.assertNotEqual(digests[0], digests[1])

    def test_a_builtin_name_wins_over_a_saved_copy(self):
        from haejo.library import builders
        shadow = dict(self.example, name='calc_arith')
        self.save('calc_arith', shadow)
        done = ReplayResult(); done.record(status='done', steps=0)
        code = self.replay(['calc_arith', '--helper', '-p', 'a=1', '-p', 'b=2', '-p', 'op=+',
                            '--receipt', str(self.output)], result=done)[0]
        self.assertEqual(0, code)
        self.assertEqual(self.identity(builders()['calc_arith']()), self.receipt()['recipe_sha256'])

    def test_load_failures_have_no_identity_and_never_connect(self):
        (self.store / 'broken.json').write_text('{"schema":', encoding='utf-8')
        for name, reason in (('nowhere', 'unknown_flow'), ('broken', 'invalid_flow')):
            with self.subTest(name=name):
                self.output.unlink(missing_ok=True)
                code, _, _, driver = self.replay([name, '--helper', '--receipt', str(self.output)])
                self.assertEqual(2, code)
                driver.assert_not_called()
                self.assertEqual({'schema': 1, 'kind': 'named_replay', 'outcome': 'not_started',
                                  'effect': 'not_started', 'reason': reason}, self.receipt())

    def test_malformed_operands_are_refused_before_loading_or_connecting(self):
        loose = self.root / 'loose'
        loose.mkdir(mode=0o755); os.chmod(loose, 0o755)
        cases = [
            ['saved_calc', '--helper', '--receipt'],
            ['saved_calc', '--helper', '--receipt=' + str(self.output)],
            ['saved_calc', '--helper', '--receipt', str(self.output), '--receipt', str(self.output)],
            ['saved_calc', '--helper', '--receipt', '--yes'],
            ['--receipt', str(self.output), 'saved_calc'],
            self.flagged('--flow-sha256', 'a' * 64),
            self.flagged('--auto-repair', 'codex'),
            ['saved_calc', '--helper', '--receipt', 'relative.json'],
            # A -p/--param value must not hide the flag or a second one.
            ['saved_calc', '--helper', '-p', '--receipt', str(self.output)],
            ['saved_calc', '--helper', '--param', '--receipt', '--receipt', str(self.output)],
            ['saved_calc', '--helper', '--receipt', '-p', 'a=12', str(self.output)],
            self.flagged('-p', '--receipt'),
            self.flagged('--flow-sha256=' + 'a' * 64),
            self.flagged('--auto-repair=codex'),
            self.flagged('--max-repairs=2'),
            self.flagged('--repair-timeout=5'),
            ['saved_calc', '--helper', '--receipt', str(loose / 'receipt.json')],
        ]
        with patch.object(cli, '_load_recipe', side_effect=AssertionError('loaded')):
            for args in cases:
                with self.subTest(args=args):
                    code, stdout, stderr, driver = self.replay(args)
                    self.assertEqual(2, code)
                    self.assertIn('invalid_run_receipt', stderr)
                    driver.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertEqual([], list(loose.iterdir()))

    def test_public_replay_refuses_receipt_operands_hidden_by_other_options(self):
        destination = str(self.output)
        cases = [
            ['saved_calc', '--receipt', '-p', 'a=12', destination],
            ['saved_calc', '--receipt', '--task', 'new', destination],
            ['saved_calc', '--task', 'new', '--goal', '--receipt', destination],
            ['saved_calc', '--receipt', '--journal-dir', str(self.root), destination],
        ]
        with (patch.object(cli, '_task_binding') as bind_task,
              patch.object(cli, '_load_recipe') as load,
              patch.object(cli, '_make_driver') as driver):
            for args in cases:
                with self.subTest(args=args), redirect_stderr(io.StringIO()) as stderr:
                    self.assertEqual(2, cli.main(['replay', *args]))
                    self.assertIn('invalid_run_receipt', stderr.getvalue())
        bind_task.assert_not_called()
        load.assert_not_called()
        driver.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_approval_states_and_publish_failure(self):
        for gate, code, outcome in [('approval_pending', 4, 'approval_pending'),
                                    ('approval_denied', 1, 'approval_refused')]:
            with self.subTest(gate=gate):
                self.output.unlink(missing_ok=True)
                app = Calculator()
                self.assertEqual(code, self.replay(self.flagged(), app, approval={'type': gate})[0])
                self.assertEqual([], app.calls)
                body = self.receipt()
                self.assertEqual((outcome, 'not_started'), (body['outcome'], body['effect']))
                self.assertIn('recipe_sha256', body)
        self.output.unlink()
        app = Calculator()
        act = app.act

        def create_during_run(*args, **kwargs):
            self.output.write_bytes(b'keep')
            return act(*args, **kwargs)

        app.act = create_during_run
        code, stdout, stderr, _ = self.replay(self.flagged(), app)
        self.assertEqual(0, code)
        self.assertIn('408', stdout)
        self.assertIn('run_receipt_write_failed', stderr)
        self.assertEqual(b'keep', self.output.read_bytes())
        self.assertEqual([], list(self.root.glob('.haejo-receipt-*')))


class RecipeIdentityBytesTests(unittest.TestCase):
    """The named-replay identity is sha256 of fixed, independently stated bytes."""

    GOLDEN_SOURCE = ('{"schema":2,"name":"golden","target":"com.apple.calculator",'
                     '"params":{"unused":"\\ud800","label":"\uacc4\uc0b0 \u2713"},'
                     '"steps":[{"action":"click","selector":{"role":"Button","identifier":"One"},'
                     '"safety":{"effects":["write_ephemeral"],"reversibility":"reversible"},'
                     '"postcondition":{"field":{"identifier":"StandardInputView"},"attribute":"Value","exists":true}}]}')
    # Flow.to_json(compact=True) order, UTF-8 for ordinary text, a backslash
    # escape only for the lone surrogate the JSON source carried.
    GOLDEN_BYTES = (b'{"name":"golden","target":"com.apple.calculator","schema":2,"steps":[{"action":"click",'
                    b'"selector":{"role":"Button","identifier":"One","in_focused_window":false},'
                    b'"postcondition":{"field":{"identifier":"StandardInputView","in_focused_window":false},'
                    b'"attribute":"Value","exists":true},"safety":{"effects":["write_ephemeral"],'
                    b'"data_classes":["none"],"resource":{"scope":"unknown"},"destination":{"kind":"none"},'
                    b'"reversibility":"reversible","evidence":[],"unknowns":[]}}],'
                    b'"params":{"unused":"\\ud800","label":"\xea\xb3\x84\xec\x82\xb0 \xe2\x9c\x93"}}')

    def identify(self, source):
        from haejo.execution_summary import ReviewedRunReceipt
        from haejo.flow import Flow
        with tempfile.TemporaryDirectory() as temporary:
            receipt = ReviewedRunReceipt(str(Path(temporary).resolve() / 'r.json'), None, named=True)
            try:
                receipt.identify_recipe(Flow.from_json(source))
            finally:
                receipt.close()
        return receipt.recipe_sha256

    def test_golden_bytes_surrogate_and_unicode(self):
        self.assertEqual(hashlib.sha256(self.GOLDEN_BYTES).hexdigest(), self.identify(self.GOLDEN_SOURCE))
        self.assertEqual('0be4ae0b9023425686d8e1b8536d5b6633180d970ea3d70a19b099a47bb259eb',
                         self.identify(self.GOLDEN_SOURCE))
        # The literal six characters \ud800 are a different recipe from the lone surrogate.
        literal = self.GOLDEN_SOURCE.replace('"\\ud800"', '"\\\\ud800"')
        self.assertNotEqual(self.identify(self.GOLDEN_SOURCE), self.identify(literal))

    def test_help_documents_the_receipt_without_connecting(self):
        out = io.StringIO()
        with patch.object(cli, '_make_driver', side_effect=AssertionError('connected')), redirect_stdout(out):
            self.assertEqual(0, cli.main(['replay', '--help']))
        text = out.getvalue()
        for phrase in ('--receipt /absolute/private/new.json', 'not --receipt=', '--flow-sha256', 'auto-repair'):
            self.assertIn(phrase, text)


@unittest.skipUnless(os.name == 'posix', 'private run receipts require POSIX descriptors')
class NamedReceiptOperandTests(unittest.TestCase):
    """`--receipt` right after an option that takes a value is refused on every entry."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.receipt = self.root / 'receipt.json'
        self.journal = self.root / 'journal'
        self.document = self.root / 'owned-document.txt'
        self.flow = None

    def entry(self, how, args):
        from haejo.flow import Flow
        flow = Flow.from_json(json.dumps(calculator_example()))
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.object(cli, '_load_recipe', return_value=flow) as load,
              patch.object(cli, '_run_flow', return_value=0) as run,
              patch.object(cli, '_make_driver', side_effect=AssertionError('connected')),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            if how == 'main':
                code = cli.main(['replay', *args])
            elif how == 'dispatch':
                code = cli._dispatch('replay', list(args))
            else:
                code = cli._dispatch_command('replay', list(args))
        return code, load.call_count, run.call_count, stderr.getvalue(), run

    def test_a_receipt_taken_as_another_options_value_never_runs(self):
        receipt = str(self.receipt)
        cases = [
            ['fixture', '--helper', '--document', '--receipt', receipt, str(self.document)],
            ['fixture', '--helper', '--window-id', '--receipt', receipt, '42'],
            ['fixture', '--helper', '--window-match', '--receipt', receipt, 'newest'],
            ['fixture', '--helper', '--approval', '--receipt', receipt, 'ap_0123456789abcdef'],
            ['fixture', '--helper', '--repair-packet', '--receipt', receipt, str(self.root / 'packet.json')],
            ['fixture', '--helper', '--trace', '--receipt', receipt, str(self.root / 'trace.json')],
            ['fixture', '--helper', '--think', '--receipt', receipt, '2'],
            ['fixture', '--helper', '--journal-dir', '--receipt', receipt, str(self.journal)],
            ['fixture', '--helper', '--receipt', '--journal-dir', str(self.journal), receipt],
        ]
        for how in ('main', 'dispatch', 'command'):
            for args in cases:
                with self.subTest(how=how, args=args):
                    code, loads, runs, stderr, _ = self.entry(how, args)
                    self.assertEqual((2, 0, 0), (code, loads, runs))
                    self.assertIn('invalid_run_receipt', stderr)
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.journal.exists())

    def test_well_formed_scope_options_before_a_receipt_route_once(self):
        cases = [
            ['fixture', '--helper', '--document', str(self.document), '--receipt', '{receipt}'],
            ['fixture', '--helper', '--window-id', '42', '--receipt', '{receipt}'],
            ['fixture', '--helper', '--think', '2', '--receipt', '{receipt}'],
        ]
        for how in ('dispatch', 'command'):
            for number, template in enumerate(cases):
                with self.subTest(how=how, args=template):
                    path = self.root / f'{how}-{number}.json'
                    args = [str(path) if word == '{receipt}' else word for word in template]
                    code, loads, runs, stderr, run = self.entry(how, args)
                    self.assertEqual((0, 1, 1, ''), (code, loads, runs, stderr))
                    forwarded = run.call_args.args[1]
                    self.assertNotIn('--receipt', forwarded)
                    self.assertNotIn(str(path), forwarded)
                    body = json.loads(path.read_bytes())
                    self.assertEqual(('named_replay', 'flow_ir_compact_json_v1'),
                                     (body['kind'], body['recipe_identity']))


class OutcomeEvidenceBoundaryTests(unittest.TestCase):
    """Malformed evidence is unknown, and a host receipt certifies only its own step."""

    @staticmethod
    def outcome(result):
        from haejo.execution_summary import RunOutcomeState
        state = RunOutcomeState()
        state.observe(result)
        return state.snapshot()['outcome']

    @staticmethod
    def receipt_event(event_id, name='click', state='confirmed'):
        return {'event_id': event_id, 'state': state, 'action': {'name': name}, 'effects': ['write_persistent']}

    def test_a_current_host_receipt_verifies_its_own_terminal_step(self):
        result = ReplayResult()
        result.events.append(self.receipt_event('e1'))
        result.record(status='ok', step=0, action='click', verified=None)
        result.record(status='done', steps=1)
        self.assertEqual('verified', self.outcome(result))

    def test_host_event_without_effect_evidence_is_unchecked(self):
        result = ReplayResult()
        event = self.receipt_event('e1')
        del event['effects']
        result.events.append(event)
        result.record(status='ok', step=0, action='click', verified=None)
        result.record(status='done', steps=1)
        self.assertEqual('completed_unchecked', self.outcome(result))

    def test_a_branch_retains_only_its_terminal_actions_own_receipt(self):
        from haejo.flow import Flow, Step, _follow_branch
        branch = Step('decide', params={'into': 'choice', 'branches': {'A': [Step('click')]}})
        flow = Flow('branch', 'com.apple.calculator', [branch])
        for later_unchecked, expected in ((False, 'verified'), (True, 'completed_unchecked')):
            with self.subTest(later_unchecked=later_unchecked):
                child = ReplayResult()
                child.events.append(self.receipt_event('e1'))
                child.record(status='ok', step=0, action='click')
                if later_unchecked:
                    child.record(status='ok', step=1, action='click')
                child.record(status='done', steps=1 + later_unchecked)
                parent = ReplayResult()
                parent.record(status='decided', step=0, action='decide')
                with patch('haejo.flow.replay', return_value=child):
                    combined = _follow_branch(None, flow, branch, 0, {'choice': 'A'}, parent,
                                              narrate=None, escalate=None, budget=0, decide=None,
                                              walk=None, prepare_commit=None, after_commit=None)
                self.assertEqual(('e1',), combined.row_events[1])
                self.assertEqual(expected, self.outcome(combined))

    def test_an_earlier_receipt_never_certifies_a_later_unchecked_action(self):
        for later_event in (None, self.receipt_event('e2', state='dispatched')):
            with self.subTest(later_event=later_event):
                result = ReplayResult()
                result.events.append(self.receipt_event('e1'))
                result.record(status='ok', step=0, action='click', verified=None)
                if later_event is not None:
                    result.events.append(later_event)
                result.record(status='ok', step=1, action='click', verified=None)
                result.record(status='done', steps=2)
                self.assertEqual('completed_unchecked', self.outcome(result))

    def test_a_local_postcondition_still_verifies_and_receipt_bytes_stay_put(self):
        result = ReplayResult()
        result.events.append(self.receipt_event('e1', state='dispatched'))
        result.record(status='ok', step=0, action='click', verified='postcond')
        result.record(status='done', steps=1)
        self.assertEqual('verified', self.outcome(result))

    def test_an_input_event_without_a_state_is_not_called_unsent(self):
        result = ReplayResult()
        result.ok = False
        result.events = [{'action': {'name': 'click'}, 'effects': ['write_ephemeral']}]
        result.log = [{'status': 'error', 'step': 1, 'action': 'click', 'error': 'target_missing'}]
        state = RunOutcomeState()
        state.observe(result)
        self.assertEqual('unknown', state.snapshot()['effect'])

    def test_malformed_evidence_is_unknown_and_never_raises(self):
        def base():
            result = ReplayResult()
            result.events.append(self.receipt_event('e1'))
            result.record(status='ok', step=0, action='click', verified=None)
            result.record(status='done', steps=1)
            return result

        cases = {}
        result = base(); result.events[0]['action'] = None
        cases['action None'] = (result, 'unknown')
        result = base(); result.events[0]['action'] = {'name': []}
        cases['action name list'] = (result, 'unknown')
        result = base(); result.events[0]['effects'] = [None]
        cases['effect list contains None'] = (result, 'unknown')
        result = base(); del result.ok
        cases['missing ok'] = (result, 'unknown')
        result = base(); result.log.append('trailing text')
        cases['non-dict trailing row'] = (result, 'unknown')
        result = ReplayResult(); result.record(status='gated', step=0, gate=[], action_effect='not_started')
        cases['gate list'] = (result, 'unknown')
        result = ReplayResult(); result.record(status='error', step=0, error={})
        cases['error dict'] = (result, 'unknown')
        result = base(); result.events.append('event text')
        cases['non-dict event'] = (result, 'unknown')
        result = base(); result.log[0]['step'] = '0'
        cases['string step'] = (result, 'unknown')
        for label, (result, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(expected, self.outcome(result))

    def test_the_engine_binds_each_step_row_to_its_own_events(self):
        from haejo.flow import Flow, replay
        from tests.test_flow_safety_defaults import Calculator
        app = Calculator()
        result = replay(app, Flow.from_json(json.dumps(calculator_example())))
        self.assertTrue(result.ok)
        ids = [event.get('event_id') for event in result.events]
        bound = [event_id for index, row in enumerate(result.log) if row.get('status') == 'ok'
                 for event_id in result.row_events.get(index, ())]
        self.assertEqual(sorted(ids), sorted(bound), 'every dispatch event belongs to exactly one step row')
        self.assertTrue(all(isinstance(key, int) and result.log[key].get('status') == 'ok'
                            for key in result.row_events))
        for row in result.log:
            self.assertNotIn('event_ids', row)

    def test_logging_on_and_off_print_the_same_for_odd_engine_evidence(self):
        import contextlib as _contextlib
        odd = ReplayResult()
        odd.events.append({'state': 'confirmed', 'action': None})
        odd.record(status='ok', step=0, action='click', verified=None)
        odd.record(status='done', steps=1)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            flow = root / 'flow.json'
            flow.write_text(json.dumps(calculator_example()), encoding='utf-8')
            outputs = []
            for logging in (True, False):
                out, err = io.StringIO(), io.StringIO()
                with patch('haejo.access_log.log_directory', return_value=root / ('logs-%s' % logging)), \
                     patch('haejo.access_log.load_preferences',
                           return_value={'logging_enabled': logging, 'retention_days': 30}), \
                     patch('haejo.session.sandboxed', return_value=False), patch('haejo.session.KeepAwake'), \
                     patch.object(cli, '_make_driver', return_value=Calculator()), \
                     patch.object(cli, '_indicator_for', return_value=_contextlib.nullcontext()), \
                     patch('haejo.flow.replay', return_value=odd), redirect_stdout(out), redirect_stderr(err):
                    code = cli.main(['run', str(flow), '--helper', '--think', '0'])
                outputs.append((code, out.getvalue(), err.getvalue()))
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(0, outputs[0][0])
            rows = [json.loads(line) for path in (root / 'logs-True').glob('*.jsonl')
                    for line in path.read_text().splitlines()]
            outcome, = [row for row in rows if row['event'] == 'run_outcome']
            self.assertEqual('unknown', outcome['outcome'])
