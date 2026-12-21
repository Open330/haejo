try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from haejo.access_log import AccessLog, AccessLoggingDriver, recent_logs, current


class AccessLogTests(unittest.TestCase):
    def test_actual_receipts_exclude_argument_response_and_exception_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            log = AccessLog('first-run', root=Path(folder)/'Haejo/Logs')
            inner = Mock()
            inner.observe.return_value = dict(type='observation', tree='SECRET screen contents')
            inner.act.return_value = dict(type='acted', text='SECRET text', detail='SECRET result')
            inner.ask.side_effect = ValueError('SECRET exception')
            driver = AccessLoggingDriver(inner, log)
            observed = driver.observe('com.apple.TextEdit')
            self.assertIs(observed, inner.observe.return_value)
            action = dict(name='set_value', value='SECRET input')
            driver.act('SECRET observation id', 'com.apple.TextEdit', action)
            with self.assertRaisesRegex(ValueError, 'SECRET exception'):
                driver.ask('SECRET prompt')
            log.task_result(dict(status='failed', stage='verify', error='new_window_not_unique',
                                 text='SECRET document', detail='SECRET detail', identity_reads=8))
            log.finish(1); log.close()
            data = log.path.read_text()
            self.assertNotIn('SECRET', data)
            events = [json.loads(line) for line in data.splitlines()]
            self.assertEqual('command_start', events[0]['event'])
            self.assertEqual('command_end', events[-1]['event'])
            self.assertEqual(1, events[-1]['exit_code'])
            self.assertTrue(any(e.get('action') == 'set_value' for e in events))
            self.assertTrue(any(e.get('error') == 'new_window_not_unique' for e in events))
            inner.act.assert_called_once_with('SECRET observation id', 'com.apple.TextEdit', action)
            if os.name != 'nt':
                self.assertEqual(0o600, log.path.stat().st_mode & 0o777)
                self.assertEqual(0o700, log.path.parent.stat().st_mode & 0o777)

    def test_symlink_directory_and_file_are_not_followed_and_logging_is_nonfatal(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder); (base/'outside').mkdir(); (base/'Haejo').symlink_to(base/'outside')
            with contextlib.redirect_stderr(io.StringIO()):
                log = AccessLog('observe', root=base/'Haejo/Logs')
            self.assertIsNone(log.fd)
            self.assertFalse((base/'outside/Logs').exists())
            root = base/'Good/Logs'; log = AccessLog('observe', root=root); log.close()
            secret = base/'secret'; secret.write_text('PRIVATE')
            (root/('haejo-20260101T000000000000Z-'+'0'*32+'.jsonl')).symlink_to(secret)
            self.assertEqual(1, len(recent_logs(root)['files']))
            self.assertEqual('PRIVATE', secret.read_text())

    def test_retention_and_truncation_preserve_other_files_and_command_outcome(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'Haejo/Logs'; root.mkdir(parents=True)
            sentinel = root/'keep.jsonl'; sentinel.write_text('KEEP')
            with patch('haejo.access_log.MAX_FILES', 2):
                for _ in range(3):
                    log = AccessLog('observe', root=root); log.close()
            self.assertEqual(2, len(recent_logs(root)['files']))
            with patch('haejo.access_log.MAX_FILE', 1):
                log = AccessLog('observe', root=root)
                log.event('access_start', operation='observe')
                log.event('access_start', operation='observe')
                log.finish(0); log.close()
            events = [json.loads(line) for line in log.path.read_text().splitlines()]
            self.assertEqual(1, sum(e['event']=='log_truncated' for e in events))
            self.assertEqual('command_end', events[-1]['event'])
            self.assertEqual('KEEP', sentinel.read_text())

    def test_a_file_pruned_by_another_run_does_not_cost_this_receipt(self):
        """Two runs at the cap prune the same oldest file; the slower one still logs."""
        from haejo import access_log
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'Haejo/Logs'; root.mkdir(parents=True)
            with patch('haejo.access_log.MAX_FILES', 2):
                for _ in range(2):
                    AccessLog('observe', root=root).close()
                real = access_log._files
                def raced(directory):
                    rows = real(directory)
                    for path, _ in rows: path.unlink()  # the other run got there first
                    return rows
                stderr = io.StringIO()
                with patch('haejo.access_log._files', raced), contextlib.redirect_stderr(stderr):
                    log = AccessLog('observe', root=root)
                self.assertIsNotNone(log.path); self.assertTrue(log.path.exists())
                self.assertEqual('', stderr.getvalue())
                log.close()

    def test_main_covers_connection_failure_and_resets_scope_without_stdout_noise(self):
        from haejo import cli
        from haejo.helper import HelperUnavailable
        with tempfile.TemporaryDirectory() as folder, \
             patch('haejo.access_log.log_directory', return_value=Path(folder)/'Haejo/Logs'), \
             patch.object(cli, '_make_driver', side_effect=HelperUnavailable('SECRET')), \
             patch('haejo.session.sandboxed', return_value=False), \
             patch('haejo.session.KeepAwake'), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(1, cli.main(['first-run', '--helper', '--yes']))
            self.assertEqual('helper_unavailable', json.loads(output.getvalue())['error'])
            self.assertIsNone(current.get())
            files = list((Path(folder)/'Haejo/Logs').glob('*.jsonl'))
            self.assertEqual(1, len(files))
            data = files[0].read_text()
            self.assertNotIn('SECRET', data)
            self.assertEqual('command_end', json.loads(data.splitlines()[-1])['event'])

    def test_successful_cli_uses_same_wrapped_connection_and_records_accesses(self):
        from haejo import cli
        native = Mock(); native.capabilities = {'observe.window_identity'}
        native.observe.return_value = dict(type='observation', tree='SECRET screen')
        native.act.return_value = dict(type='acted')
        def task(driver):
            self.assertEqual(native.capabilities, driver.capabilities)
            driver.observe('com.apple.TextEdit')
            driver.act('observation', 'com.apple.TextEdit', dict(name='set_value', value='SECRET input'))
            return dict(type='first_run', status='text_verified', stage='complete', foreground_verified=True)
        with tempfile.TemporaryDirectory() as folder, \
             patch('haejo.access_log.log_directory', return_value=Path(folder)/'Haejo/Logs'), \
             patch('haejo.helper.InheritedHelperDriver', return_value=native), \
             patch('haejo.first_run.run_first_task', side_effect=task), \
             patch('haejo.session.sandboxed', return_value=False), patch('haejo.session.KeepAwake'), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(0, cli.main(['first-run', '--helper', '--yes']))
            self.assertTrue(json.loads(output.getvalue())['foreground_verified'])
            native.close.assert_called_once()
            records = list((Path(folder)/'Haejo/Logs').glob('*.jsonl'))
            data = records[0].read_text()
            self.assertNotIn('SECRET', data)
            events = [json.loads(line) for line in data.splitlines()]
            self.assertEqual(['observe', 'act'], [e['operation'] for e in events if e['event']=='access_start'])
            self.assertTrue(any(e.get('foreground_verified') is True for e in events))

    def test_storage_failure_does_not_change_action_result_or_repeat_dispatch(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stderr(io.StringIO()), \
             patch('haejo.access_log.os.write', side_effect=OSError('SECRET disk failure')):
            log = AccessLog('observe', root=Path(folder)/'Haejo/Logs')
            inner = Mock(); inner.act.return_value = {'type':'acted'}
            driver = AccessLoggingDriver(inner, log)
            self.assertIs(driver.act('obs', 'com.apple.TextEdit', {'name':'read'}), inner.act.return_value)
            inner.act.assert_called_once()
            log.finish(0); log.close()

    def test_a_failed_run_names_its_reason_without_free_text(self):
        # 29 of 50 failed receipts on 2026-10-24..25 ended with exit 1 and no
        # code, so the history said only "failed".
        from haejo import cli
        with tempfile.TemporaryDirectory() as folder, \
             patch('haejo.access_log.log_directory', return_value=Path(folder)/'Haejo/Logs'), \
             contextlib.redirect_stderr(io.StringIO()):
            flow = Path(folder)/'flow.json'
            flow.write_text('{"SECRET": ')
            self.assertEqual(2, cli.main(['run', str(flow)]))
            rows = [json.loads(line) for line in
                    next((Path(folder)/'Haejo/Logs').glob('*.jsonl')).read_text().splitlines()]
        result = next(r for r in rows if r['event'] == 'task_result')
        self.assertEqual(('failed', 'invalid_flow', 'load'), (result['status'], result['error'], result['stage']))
        self.assertNotIn('SECRET', json.dumps(rows))
        self.assertEqual(2, rows[-1]['exit_code'])

    def test_record_failure_keeps_only_closed_codes(self):
        from haejo.access_log import record_failure
        with tempfile.TemporaryDirectory() as folder:
            log = AccessLog('run', root=Path(folder)/'Logs')
            token = current.set(log)
            try:
                record_failure('Selector "SECRET" missing', 'replay')
            finally:
                current.reset(token)
                log.close()
            row = json.loads(log.path.read_text().splitlines()[-1])
        self.assertEqual(('unknown_failure', 'replay'), (row['error'], row['stage']))

    def test_cli_logs_lists_without_screen_or_new_log(self):
        from haejo import cli
        with tempfile.TemporaryDirectory() as folder, \
             patch('haejo.access_log.log_directory', return_value=Path(folder)/'Haejo/Logs'), \
             patch.object(cli, '_make_driver') as make, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(0, cli.main(['logs', '--json']))
            self.assertEqual([], json.loads(output.getvalue())['files'])
            make.assert_not_called()
            self.assertFalse((Path(folder)/'Haejo/Logs').exists())


class RunOutcomeHistoryTests(unittest.TestCase):
    """A logged saved-Flow run ends with exactly one typed, content-free outcome row."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(os.path.realpath(self.temporary.name))
        self.logs = self.root / 'Haejo/Logs'
        self.flows = self.root / 'flows'
        self.flows.mkdir()
        from haejo.command_help import calculator_example
        self.recipe = calculator_example()
        self.recipe['name'] = 'saved_calc'
        self.recipe['steps'][-1]['intent_text'] = 'PRIVATE_SENTINEL'
        self.flow = self.flows / 'saved_calc.json'
        self.flow.write_text(json.dumps(self.recipe), encoding='utf-8')

    def run_cli(self, args, app=None, *, approval=None, logging=True, streams=None):
        from haejo import cli
        from tests.test_flow_safety_defaults import Calculator
        app = Calculator() if app is None else app
        preferences = {'logging_enabled': logging, 'retention_days': 30}
        stdout, stderr = streams if streams is not None else (io.StringIO(), io.StringIO())
        with patch('haejo.access_log.log_directory', return_value=self.logs), \
             patch('haejo.access_log.load_preferences', return_value=preferences), \
             patch('haejo.session.sandboxed', return_value=False), patch('haejo.session.KeepAwake'), \
             patch.object(cli, '_make_driver', return_value=app), \
             patch.object(cli, '_indicator_for', return_value=contextlib.nullcontext()), \
             patch('haejo.store.default_directory', return_value=str(self.flows)), \
             patch('haejo.store.builtin_directory', return_value=None), \
             patch('haejo.menu_approval.enabled', return_value=approval is not None), \
             patch('haejo.menu_approval.plan', return_value=({}, [], approval)), \
             patch('haejo.menu_approval.finish'), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(list(args))
        return code, app

    def run_guided_session(self, payload, *, args=None, app=None, logging=True):
        from haejo import cli
        from tests.test_flow_safety_defaults import Calculator
        app = Calculator() if app is None else app
        app.close = Mock()
        stream_out, stream_err = io.StringIO(), io.StringIO()
        if args is None:
            args = ['com.apple.calculator', '--helper', '--guide', '--steps']
        with tempfile.TemporaryFile(mode='w+', encoding='utf-8') as stream:
            stream.write(payload)
            stream.seek(0)
            with patch.object(cli.sys, 'stdin', stream), patch('haejo.flow_library._readiness', return_value={}):
                code, app = self.run_cli(['session', *args], app, logging=logging, streams=(stream_out, stream_err))
        app.close.assert_called_once()
        return code, app, stream_out.getvalue(), stream_err.getvalue()

    def events(self):
        files = sorted(self.logs.glob('haejo-*.jsonl'))
        self.assertEqual(1, len(files))
        data = files[0].read_text()
        for private in ('PRIVATE_SENTINEL', str(self.flows)):
            self.assertNotIn(private, data)
        return [json.loads(line) for line in data.splitlines()]

    def outcome(self):
        events = self.events()
        rows = [e for e in events if e['event'] == 'run_outcome']
        self.assertEqual(1, len(rows), events)
        row = rows[0]
        self.assertEqual('command_end', events[-1]['event'])
        self.assertLess(events.index(row), len(events) - 1)
        self.assertLessEqual(set(row), {'schema', 'sequence', 'event', 'at', 'elapsed_ms',
                                        'outcome', 'effect', 'reason', 'step_index'})
        return {k: row[k] for k in ('outcome', 'effect', 'reason', 'step_index') if k in row}

    def test_file_run_and_named_replay_record_verified_once(self):
        for args in (['run', str(self.flow), '--helper', '--think', '0'],
                     ['replay', 'saved_calc', '--helper', '--think', '0']):
            with self.subTest(args=args[0]):
                for old in self.logs.glob('*.jsonl'):
                    old.unlink()
                code, app = self.run_cli(args)
                self.assertEqual((0, '408'), (code, app.value))
                self.assertEqual({'outcome': 'verified', 'effect': 'verified',
                                  'reason': 'verification_observed'}, self.outcome())

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_ordinary_guided_steps_records_verified_and_preserves_stdout_stderr_and_exit(self):
        payload = json.dumps({'steps': self.recipe['steps']}) + '\n'
        from haejo.execution_summary import RunOutcomeState
        with patch.object(RunOutcomeState, 'observe', side_effect=AssertionError('logging disabled')):
            unlogged = self.run_guided_session(payload, logging=False)
        self.assertFalse(self.logs.exists())
        logged = self.run_guided_session(payload)
        self.assertEqual((0, '408'), (logged[0], logged[1].value))
        self.assertEqual((unlogged[0], *unlogged[2:]), (logged[0], *logged[2:]))
        self.assertEqual(unlogged[1].calls, logged[1].calls)
        self.assertEqual('session', self.events()[0]['command'])
        self.assertEqual({'outcome': 'verified', 'effect': 'verified', 'reason': 'verification_observed'}, self.outcome())

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_guided_steps_history_preserves_the_coordinator_receipt(self):
        guide = ['com.apple.calculator', '--helper', '--guide', '--steps', '--receipt']
        payload = json.dumps({'steps': self.recipe['steps']}) + '\n'
        receipts = []
        for logging in (False, True):
            path = self.root / f'receipt-{logging}.json'
            code, app, _, _ = self.run_guided_session(payload, args=guide + [str(path)], logging=logging)
            self.assertEqual((0, '408'), (code, app.value))
            receipts.append(path.read_bytes())
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual('observed', json.loads(receipts[0])['effect'])
        self.assertEqual('verified', self.outcome()['outcome'])

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_guided_receipt_distinguishes_identical_answers_independently_of_history(self):
        guide = ['com.apple.calculator', '--helper', '--guide', '--steps']
        private = self.root / 'private'
        private.mkdir(mode=0o700)
        answers = []
        for step_tail, value, expected in (
            ([], '408', ('verified', 'verified', 'verification_observed')),
            ([{'click': 'One', 'unverified_ok': True}], '4081',
             ('completed_unchecked', 'dispatched', 'verification_missing')),
        ):
            with self.subTest(value=value):
                path = private / f'{value}.json'
                payload = json.dumps({'steps': self.recipe['steps'] + step_tail}) + '\n'
                original = self.run_guided_session(payload, args=guide, logging=False)
                flagged = self.run_guided_session(payload, args=guide + ['--outcome-receipt', str(path)], logging=False)
                self.assertEqual((0, value), (flagged[0], flagged[1].value))
                self.assertEqual((original[0], *original[2:]), (flagged[0], *flagged[2:]))
                self.assertEqual(original[1].calls, flagged[1].calls)
                answers.append(flagged[2].splitlines()[-1])
                body = json.loads(path.read_text())
                self.assertEqual({'schema': 1, 'kind': 'guided_session', 'disposition': 'replayed',
                                  'run_outcome': dict(zip(('outcome', 'effect', 'reason'), expected))}, body)
                self.assertEqual(0o600, path.stat().st_mode & 0o777)
                self.assertNotIn('PRIVATE_SENTINEL', path.read_text())
        self.assertEqual(['done — 결과: 408'] * 2, answers)
        self.assertFalse(self.logs.exists())

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_guided_receipt_dispositions_and_occupied_publication_preserve_cli_result(self):
        from haejo.execution_summary import GuidedSessionOutcomeReceipt
        guide = ['com.apple.calculator', '--helper', '--guide', '--steps', '--outcome-receipt']
        private = self.root / 'private'
        private.mkdir(mode=0o700)
        for payload, code, disposition in (('', 2, 'no_flow'), ('invalid\n', 2, 'no_flow'),
                                           ('{"end_for_saved_flow":true}\n', 0, 'saved_flow_handoff')):
            with self.subTest(payload=payload):
                path = private / 'result.json'
                actual, app, _, _ = self.run_guided_session(payload, args=guide + [str(path)], logging=False)
                self.assertEqual((code, []), (actual, app.calls))
                self.assertEqual({'schema': 1, 'kind': 'guided_session', 'disposition': disposition},
                                 json.loads(path.read_text()))
                path.unlink()
        path = private / 'occupied.json'
        publish = GuidedSessionOutcomeReceipt.publish

        def occupy(receipt):
            path.write_bytes(b'keep')
            return publish(receipt)

        payload = json.dumps({'steps': self.recipe['steps']}) + '\n'
        original = self.run_guided_session(payload, args=guide[:-1], logging=False)
        with patch.object(GuidedSessionOutcomeReceipt, 'publish', occupy):
            flagged = self.run_guided_session(payload, args=guide + [str(path)], logging=False)
        self.assertEqual((original[0], *original[2:]), (flagged[0], *flagged[2:]))
        self.assertEqual(b'keep', path.read_bytes())
        self.assertEqual([path], list(private.iterdir()))
        interrupted = private / 'interrupted.json'
        with patch('haejo.cli._run_flow', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_guided_session(payload, args=guide + [str(interrupted)], logging=False)
        self.assertFalse(interrupted.exists())

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_coordinator_receipts_require_witnessed_completion_even_at_exit_zero(self):
        base = ['com.apple.calculator', '--helper']
        private = self.root / 'private'
        private.mkdir(mode=0o700)
        for mode, expected in (('pinned', (True, 'observed', None)),
                               ('unchecked', (False, 'unknown', 'verification_missing')),
                               ('chain', (False, 'unknown', 'verification_missing'))):
            with self.subTest(mode=mode):
                path = private / f'{mode}.json'
                args = base + ['--receipt', str(path)]
                recipe = self.recipe
                if mode == 'pinned':
                    args += ['--window-id', '99']
                if mode == 'unchecked':
                    recipe = {**recipe, 'steps': recipe['steps'] + [{'click': 'One', 'unverified_ok': True}]}
                if mode == 'chain':
                    args += ['--then', base[0]]
                data = json.dumps(recipe)
                with contextlib.ExitStack() as stack:
                    if mode == 'chain':
                        stack.enter_context(patch('haejo.flow_session.read_flow_line', side_effect=[data, data]))
                    stack.enter_context(patch('haejo.window_scope.bind_window', return_value=None))
                    code, app, _, _ = self.run_guided_session(data + '\n', args=args, logging=False)
                self.assertEqual(0, code)
                self.assertEqual('4081' if mode == 'unchecked' else '408', app.value)
                body = json.loads(path.read_text())
                self.assertEqual({'schema', 'ok', 'effect', 'error', 'coordination_elapsed_ms', 'helper_pid'}, set(body))
                self.assertEqual(expected, (body['ok'], body['effect'], body['error']))

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_guided_steps_classifies_unchecked_and_lost_dispatch(self):
        from tests.test_flow_safety_defaults import Calculator

        class Lost(Calculator):
            def act(self, *args, **kwargs):
                super().act(*args, **kwargs)
                return {'type': 'error', 'error': 'lost_reply', 'effect': 'unknown'}

        steps = self.recipe['steps']
        for recipe_steps, app, exit_code, expected in (
            (steps + [{'click': 'One', 'unverified_ok': True}], None, 0,
             ('completed_unchecked', 'dispatched', 'verification_missing')),
            (steps, Lost(), 1, ('dispatched_unknown', 'unknown', 'dispatch_uncertain')),
        ):
            with self.subTest(expected=expected):
                code, _, _, _ = self.run_guided_session(json.dumps({'steps': recipe_steps}) + '\n', app=app)
                self.assertEqual(exit_code, code)
                found = self.outcome()
                self.assertEqual(expected, (found['outcome'], found['effect'], found['reason']))
                next(self.logs.glob('*.jsonl')).unlink()

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_guided_steps_reports_unavailable_approval_without_input_or_denial(self):
        steps = self.recipe['steps']
        steps[-1]['safety'] = {'effects': ['write_persistent'], 'reversibility': 'reversible',
                              'resource': {'object_type': 'document', 'scope': 'item'}}
        payload = json.dumps({'steps': steps}) + '\n'
        unlogged = self.run_guided_session(payload, logging=False)
        logged = self.run_guided_session(payload)
        self.assertEqual((1, [], []), (logged[0], logged[1].calls, unlogged[1].calls))
        self.assertEqual((unlogged[0], *unlogged[2:]), (logged[0], *logged[2:]))
        self.assertEqual({'outcome': 'not_started', 'effect': 'not_started', 'reason': 'approval_unavailable'},
                         self.outcome())

    @unittest.skipIf(sys.platform == 'win32', 'interactive signed macOS session')
    def test_guided_steps_after_correction_records_only_the_accepted_replay(self):
        import pty
        from haejo import cli
        from tests.test_flow_safety_defaults import Calculator
        app = Calculator()
        app.close = Mock()
        master, slave = pty.openpty()
        try:
            with (os.fdopen(slave) as stream, patch.object(cli.sys, 'stdin', stream),
                  patch('haejo.flow_library._readiness', return_value={}),
                  patch('haejo.flow_session.read_flow_line', side_effect=[
                      '{"invalid":"PRIVATE_SENTINEL"}', json.dumps({'steps': self.recipe['steps']})]) as read):
                code, _ = self.run_cli(['session', 'com.apple.calculator', '--helper', '--guide', '--steps'], app)
        finally:
            os.close(master)
        app.close.assert_called_once()
        self.assertEqual((0, 2, '408'), (code, read.call_count, app.value))
        self.assertEqual('verified', self.outcome()['outcome'])

    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_guided_steps_has_no_history_outcome_before_accepted_replay_or_in_other_scopes(self):
        from haejo.execution_summary import RunOutcomeState
        guide = ['com.apple.calculator', '--helper', '--guide', '--steps']
        steps = json.dumps({'steps': self.recipe['steps']}) + '\n'
        document = ['com.apple.TextEdit', *guide[1:], '--document', str(self.root / 'document.txt')]
        cases = [
            (guide, '', 2), (guide, '{"invalid":"PRIVATE_SENTINEL"}\n', 2),
            (guide + ['--overview'], '{"observation_region":null}\n', 2),
            (guide, '{"end_for_saved_flow":true}\n', 0),
            (guide[:3], json.dumps(self.recipe) + '\n', 0),
            (guide + ['--reuse-guide'], steps, 0),
            (guide + ['--then', 'com.apple.calculator'], steps, 2),
            (guide + ['--window-id', '99'], steps, 0),
            (guide + ['--save', str(self.root / 'save.json')], steps, 0),
            (document, json.dumps({**self.recipe, 'target': 'com.apple.TextEdit'}) + '\n', 0),
        ]
        for args, payload, expected in cases:
            with (self.subTest(args=args, expected=expected),
                  contextlib.ExitStack() as stack,
                  patch('haejo.window_scope.bind_window', return_value=None),
                  patch('haejo.document_scope.DocumentScopedDriver', side_effect=lambda driver, *_: driver),
                  patch('haejo.document_readback.failure_readback', return_value=None)):
                if '--then' not in args:
                    stack.enter_context(patch.object(RunOutcomeState, 'observe',
                                                     side_effect=AssertionError('out-of-scope replay')))
                code, app, _, _ = self.run_guided_session(payload, args=args)
                self.assertEqual(expected, code)
                if '--then' in args:
                    self.assertEqual('408', app.value)
                if payload == '{"end_for_saved_flow":true}\n':
                    self.assertEqual([], app.calls)
                self.assertFalse(any(row['event'] == 'run_outcome' for row in self.events()))
                next(self.logs.glob('*.jsonl')).unlink()

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_real_guided_chain_uses_receiving_evidence_with_history_off(self):
        from tests.test_flow_safety_defaults import Calculator

        class Lost(Calculator):
            def act(self, *args, **kwargs):
                super().act(*args, **kwargs)
                return {'type': 'error', 'error': 'lost_reply', 'effect': 'unknown'}

        guide = ['com.apple.calculator', '--helper', '--guide', '--steps', '--then', 'com.apple.calculator']
        checked = json.dumps({'steps': self.recipe['steps']})
        unchecked = json.dumps({'steps': self.recipe['steps'] + [{'click': 'One', 'unverified_ok': True}]})
        for initial, app, expected, reads in ((checked, Calculator(), 0, 2),
                                              (unchecked, Calculator(), 1, 1),
                                              (checked, Lost(), 1, 1)):
            with (self.subTest(expected=expected, reads=reads),
                  patch('haejo.flow_session.read_flow_line', side_effect=[initial, unchecked]) as read):
                code, app, output, _ = self.run_guided_session('', args=guide, app=app, logging=False)
                self.assertEqual((expected, reads), (code, read.call_count))
                self.assertEqual(expected == 0, 'HAEJO_SESSION_NEXT' in output)
                self.assertEqual(reads, output.count('HAEJO_SESSION_READY'))
                self.assertNotIn('HAEJO_SESSION_RESUME', output)
                if not isinstance(app, Lost):
                    self.assertEqual('4081', app.value)
                    self.assertIn('done — 결과: 408', output)
                if expected != 0:
                    self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.apple.calculator', output)
                self.assertFalse(self.logs.exists())

    def test_unchecked_tail_pending_approval_lost_dispatch_and_load_failure(self):
        from tests.test_flow_safety_defaults import Calculator

        class Lost(Calculator):
            def act(self, *args, **kwargs):
                super().act(*args, **kwargs)
                return {'type': 'error', 'error': 'lost_reply', 'effect': 'unknown'}

        unchecked = dict(self.recipe, steps=self.recipe['steps'] + [{'click': 'One', 'unverified_ok': True}])
        (self.flows / 'unchecked.json').write_text(json.dumps(unchecked), encoding='utf-8')
        cases = [
            (['run', str(self.flows / 'unchecked.json'), '--helper', '--think', '0'], {}, 0,
             ('completed_unchecked', 'dispatched', 'verification_missing')),
            (['run', str(self.flow), '--helper', '--think', '0'], {'approval': {'type': 'approval_pending'}}, 4,
             ('approval_pending', 'not_started', 'approval_pending')),
            (['run', str(self.flow), '--helper', '--think', '0'], {'app': Lost()}, 1,
             ('dispatched_unknown', 'unknown', 'dispatch_uncertain')),
            (['run', str(self.flows / 'missing.json'), '--helper'], {}, 2,
             ('not_started', 'not_started', 'invalid_flow')),
            (['replay', 'nowhere', '--helper'], {}, 2,
             ('not_started', 'not_started', 'unknown_flow')),
        ]
        for args, options, code, expected in cases:
            with self.subTest(expected=expected[0], args=args[1]):
                for old in self.logs.glob('*.jsonl'):
                    old.unlink()
                self.assertEqual(code, self.run_cli(args, **options)[0])
                found = self.outcome()
                self.assertEqual(expected, (found['outcome'], found['effect'], found['reason']))

    def test_a_receipt_write_failure_keeps_the_logged_outcome(self):
        receipt_dir = self.root / 'receipts'
        receipt_dir.mkdir(mode=0o700); os.chmod(receipt_dir, 0o700)
        receipt = receipt_dir / 'r.json'
        from tests.test_flow_safety_defaults import Calculator
        app = Calculator(); act = app.act

        def occupy(*args, **kwargs):
            receipt.write_bytes(b'keep')
            return act(*args, **kwargs)

        app.act = occupy
        import hashlib
        digest = hashlib.sha256(self.flow.read_text(encoding='utf-8').encode('utf-8')).hexdigest()
        code, _ = self.run_cli(['run', str(self.flow), '--flow-sha256', digest, '--receipt', str(receipt),
                                '--helper', '--think', '0'], app)
        self.assertEqual(0, code)
        self.assertEqual(b'keep', receipt.read_bytes())
        self.assertEqual('verified', self.outcome()['outcome'])

    def test_no_log_writes_nothing_and_other_commands_add_no_outcome(self):
        from haejo.execution_summary import RunOutcomeState
        with patch.object(RunOutcomeState, 'observe', side_effect=AssertionError('untracked command')):
            code, app = self.run_cli(['run', str(self.flow), '--helper', '--think', '0'], logging=False)
        self.assertEqual((0, '408'), (code, app.value))
        self.assertEqual([], list(self.logs.glob('*.jsonl')) if self.logs.exists() else [])
        with patch('haejo.access_log.log_directory', return_value=self.logs), \
             patch('haejo.access_log.load_preferences', return_value={'logging_enabled': True, 'retention_days': 30}), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            from haejo import cli
            cli.main(['run'])  # usage refusal: no run, so no outcome row
        self.assertFalse(any(e['event'] == 'run_outcome' for e in self.events()))

    def test_do_file_keeps_its_own_log_without_reclassifying_the_nested_run(self):
        from haejo.execution_summary import RunOutcomeState
        with patch.object(RunOutcomeState, 'observe', side_effect=AssertionError('nested do command')):
            code, app = self.run_cli(['do', str(self.flow), '--helper', '--think', '0'])
        self.assertEqual((0, '408'), (code, app.value))
        events = self.events()
        self.assertEqual('do', events[0]['command'])
        self.assertFalse(any(event['event'] == 'run_outcome' for event in events))

    def test_only_one_closed_outcome_is_written_even_past_the_size_cap(self):
        from haejo import access_log
        log = AccessLog('run', root=self.logs)
        for bad in ({'outcome': 'verified', 'effect': 'dispatched', 'reason': 'verification_observed'},
                    {'outcome': 'done', 'effect': 'verified', 'reason': 'verification_observed'},
                    {'outcome': 'verified', 'effect': 'verified', 'reason': 'verification_observed', 'path': 'x'},
                    {'outcome': 'unknown', 'effect': 'unknown', 'reason': 'evidence_missing', 'step_index': -1},
                    {'outcome': [], 'effect': 'verified', 'reason': 'verification_observed'},
                    {'outcome': 'verified', 'effect': {}, 'reason': 'verification_observed'},
                    {'outcome': 'verified', 'effect': 'verified', 'reason': []},
                    'verified'):
            log.run_outcome(bad)
        log.bytes = access_log.MAX_FILE
        log.run_outcome({'outcome': 'not_started', 'effect': 'not_started', 'reason': 'run_stopped', 'step_index': 3})
        log.run_outcome({'outcome': 'verified', 'effect': 'verified', 'reason': 'verification_observed'})
        log.finish(0); log.close()
        rows = [json.loads(l) for l in log.path.read_text().splitlines()]
        outcomes = [r for r in rows if r['event'] == 'run_outcome']
        self.assertEqual([('not_started', 'not_started', 'run_stopped', 3)],
                         [(r['outcome'], r['effect'], r['reason'], r['step_index']) for r in outcomes])

    def test_state_vocabulary_is_closed(self):
        from haejo.execution_summary import RunOutcomeState, valid_outcome
        state = RunOutcomeState()
        self.assertEqual({'outcome': 'unknown', 'effect': 'unknown', 'reason': 'evidence_missing'}, state.snapshot())
        snapshot = state.snapshot(); snapshot['outcome'] = 'verified'
        self.assertEqual('unknown', state.snapshot()['outcome'], 'snapshot must be a fresh copy')
        with self.assertRaises(ValueError):
            state.set('verified', 'dispatched', 'verification_observed')
        self.assertTrue(state.approval('approval_denied', 'dispatched', 4))
        self.assertEqual({'outcome': 'approval_refused', 'effect': 'dispatched', 'reason': 'approval_refused',
                          'step_index': 4}, state.snapshot())
        self.assertFalse(state.approval('something_else'))
        self.assertFalse(valid_outcome({'outcome': 'unknown', 'effect': 'unknown', 'reason': 'evidence_missing',
                                        'step_index': True}))
