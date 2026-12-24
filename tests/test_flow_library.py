"""Saved-flow library: `haejo flows` data layer and the app's Flow page."""
from pathlib import Path
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from haejo import flow_library as L
from haejo.store import FlowStore

ROOT = Path(__file__).resolve().parents[1]
KOREAN = '계산기로_곱하기_테스트'


def seed(folder, names=None):
    """Write built-in recipes as saved flows (flows/*.json is not tracked)."""
    from haejo.library import builders
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    built = builders()
    for name in names or sorted(built):
        (folder / f'{name}.json').write_text(built[name]().to_json())
    return built


class FlowLibraryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.store = FlowStore(os.path.join(self.folder, 'lib'))
        seed(self.store.path, ['calc_arith', 'textedit_save_as'])
        raw = json.loads(Path(self.store.path, 'calc_arith.json').read_text()); raw['name'] = KOREAN
        Path(self.store.path, f'{KOREAN}.json').write_text(json.dumps(raw, ensure_ascii=False))

    def tearDown(self):
        shutil.rmtree(self.folder)

    def test_lists_every_builtin_recipe_and_reports_damage(self):
        source = Path(self.folder, 'built')
        built = seed(source)
        for f in source.glob('*.json'):
            L.import_file(str(f), store=self.store, force=True)
        Path(self.store.path, 'broken.json').write_text('{"x":')
        flows = {e['name']: e for e in L.list_flows(self.store)['flows']}
        self.assertEqual(set(built) | {KOREAN, 'broken'}, set(flows))
        self.assertEqual('corrupt_flow', flows['broken']['error'])
        self.assertTrue(all(e['ok'] for n, e in flows.items() if n != 'broken'))
        self.assertTrue(flows['calc_arith']['shadowed_by_builtin'])
        self.assertFalse(flows[KOREAN]['shadowed_by_builtin'])

    def test_lasting_steps_follow_the_run_policy(self):
        save_as = L.detail('textedit_save_as', self.store)['flow']
        self.assertEqual(1, save_as['consequential_steps'])
        self.assertEqual(['confirm'], [s['policy'] for s in save_as['steps'] if s['consequential']])
        # Calculator AC is a reversible ephemeral delete: the run does not stop for it.
        calc = L.detail('calc_arith', self.store)['flow']
        self.assertEqual(0, calc['consequential_steps'])
        self.assertEqual('계산기를 지웁니다', calc['steps'][0]['label'])

    def test_detail_describes_saved_checks_without_operands_or_runtime_outcomes(self):
        path = Path(self.store.path, 'calc_arith.json')
        raw = json.loads(path.read_text())
        steps = raw['steps']
        steps[0].update(
            postcondition={'equals': 'private-exact-result',
                           'all_of': [{'absent_role': 'private-role'}]},
            skip_if={'field': {'identifier': 'private-check-selector'}, 'exists': True},
            ready_when={'field': {'identifier': 'private-hint-selector'},
                        'attribute': 'Value', 'equals': 'private-ready-value'},
        )
        steps[1].pop('postcondition', None)
        steps[1].pop('ready_when', None)
        steps[1].update(expect='private-legacy-text', unverified_ok=True)
        steps.extend([
            {'action': 'wait_until', 'until': {'contains': 'private-wait-text'}, 'timeout_s': 15},
            {'action': 'click', 'selector': {'identifier': 'another-button'}},
        ])
        path.write_text(json.dumps(raw))

        flow = L.detail('calc_arith', self.store)['flow']
        self.assertTrue(flow['ok'], flow.get('detail'))
        checks = [step['verification'] for step in flow['steps']]
        self.assertEqual({
            'outcome': 'not_run',
            'checks': [
                {'kind': 'postcondition', 'predicates': ['equals', 'all_of']},
                {'kind': 'skip_if', 'predicates': ['exists']},
                {'kind': 'ready_when', 'predicates': ['equals']},
            ],
            'unverified_ok': False,
        }, checks[0])
        self.assertEqual({'outcome': 'not_run', 'checks': [
            {'kind': 'expect', 'predicates': ['contains']},
        ], 'unverified_ok': True}, checks[1])
        self.assertEqual([{'kind': 'until', 'predicates': ['contains']}], checks[-2]['checks'])
        self.assertEqual({'outcome': 'not_run', 'checks': [], 'unverified_ok': False}, checks[-1])
        self.assertNotIn('private-', json.dumps(flow))
        summaries = L.list_flows(self.store)['flows']
        self.assertTrue(all('readiness' not in item and 'steps' not in item for item in summaries))

    def test_detail_preflights_an_unlocked_console_without_launch_or_ax(self):
        def app(bundle, name, *, policy=0, pid=42):
            return SimpleNamespace(bundleIdentifier=lambda: bundle, localizedName=lambda: name,
                                   activationPolicy=lambda: policy, processIdentifier=lambda: pid,
                                   isTerminated=lambda: False)

        path = Path(self.store.path, 'preflight_app.json')
        raw = json.loads(Path(self.store.path, 'calc_arith.json').read_text())
        other = app('test.other', 'Other')
        regular = app('test.editor', 'Editor')
        agent = app('test.editor.agent', 'Editor', policy=2)
        unusable = app('test.editor', 'Editor', pid=-1)
        backend = Mock()
        cases = [
            ('TEST.EDITOR', [regular], None, 'available', 'target_running', 'running'),
            ('Editor', [agent, regular], None, 'available', 'target_running', 'running'),
            ('Editor', [agent], None, 'unknown', 'app_name_unresolved', 'unknown'),
            ('Editor', [regular, app('test.another', 'Editor')], None,
             'unknown', 'app_resolution_ambiguous', 'unknown'),
            ('test.editor', [unusable], None, 'unknown', 'app_process_unavailable', 'unknown'),
            ('test.editor', [other], '/Applications/Editor.app',
             'available', 'target_installed', 'installed'),
            ('test.editor', [other], None, 'unknown', 'app_not_found', 'not_found'),
            ('test.editor', [], None, 'unknown', 'workspace_unavailable', 'unknown'),
        ]
        with patch.object(L.sys, 'platform', 'darwin'), \
                patch('haejo.session.lock_state', return_value={
                    'on_console': True, 'locked': False, 'login_done': True,
                }), patch('haejo.app_launch.NativeLaunchBackend', return_value=backend):
            for target, apps, installed, status, reason, target_state in cases:
                with self.subTest(target=target, reason=reason):
                    backend.reset_mock()
                    backend.workspace.runningApplications.return_value = apps
                    backend.resolve.return_value = installed
                    raw['target'] = target
                    path.write_text(json.dumps(raw))
                    self.assertEqual({'status': status, 'reason': reason, 'target_state': target_state},
                                     L.detail('preflight_app', self.store)['flow']['readiness'])
                    backend.start.assert_not_called()
                    backend.pump.assert_not_called()
                    if reason not in ('target_installed', 'app_not_found'):
                        backend.resolve.assert_not_called()

    def test_reviewed_copy_runs_its_own_target_and_refuses_changed_contents(self):
        from contextlib import redirect_stderr
        from haejo import cli

        path = Path(self.store.path, 'calc_arith.json')
        raw = json.loads(path.read_text())
        raw['target'] = 'unrelated.application'
        path.write_text(json.dumps(raw))
        with patch.object(L, '_readiness', return_value={}) as check:
            detail = L.detail('calc_arith', self.store)['flow']
        self.assertEqual('unrelated.application', detail['target'])
        self.assertTrue(detail['shadowed_by_builtin'])
        check.assert_called_once_with('unrelated.application')
        self.assertEqual('com.apple.calculator', cli._load_recipe('calc_arith').target)
        args = ['run', str(path), '--flow-sha256', detail['content_sha256']]
        with patch.object(cli, '_run_flow', return_value=0) as dispatch:
            self.assertEqual(0, cli.main(args))
            self.assertEqual('unrelated.application', dispatch.call_args.args[0].target)
            dispatch.reset_mock()
            path.write_text(path.read_text() + '\n')
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                self.assertEqual(2, cli.main(args))
            self.assertIn('flow_changed', stderr.getvalue())
            dispatch.assert_not_called()

    def test_strict_run_accepts_literal_argument_values_and_preserves_legacy_binding(self):
        from haejo import cli

        path = Path(self.store.path, 'strict_flow.json')
        raw = {'schema': 2, 'name': 'strict_flow', 'target': 'com.apple.calculator',
               'params': {'label': 'saved default'},
               'steps': [{'action': 'read', 'selector': {'identifier': '{{label}}'}}]}
        path.write_text(json.dumps(raw), encoding='utf-8')
        with patch.object(L, '_readiness', return_value={}):
            entry = L.detail('strict_flow', self.store)['flow']
        digest = entry['content_sha256']
        self.assertEqual(['label'], entry['strict_run_parameters'])
        args = [str(path), '--flow-sha256', digest]
        with patch.object(cli, '_run_flow', return_value=0) as dispatch:
            for flags, expected in (([], 'saved default'), (['--param', 'label='], ''),
                                    (['-p', 'label=one=two'], 'one=two')):
                with self.subTest(flags=flags):
                    self.assertEqual(0, cli._dispatch_command('run', args + ['--strict-params', *flags]))
                    self.assertEqual(expected, dispatch.call_args.args[0].steps[0].selector.identifier)
            raw['steps'][0]['selector']['identifier'] = '{{legacy}}'
            path.write_text(json.dumps(raw), encoding='utf-8')
            with patch.object(L, '_readiness', return_value={}):
                digest = L.detail('strict_flow', self.store)['flow']['content_sha256']
            self.assertEqual(0, cli._dispatch_command('run', [str(path), '--flow-sha256', digest,
                                                             '-p', 'legacy=first', '--param', 'legacy=last']))
            self.assertEqual('last', dispatch.call_args.args[0].steps[0].selector.identifier)

    def test_strict_run_rejects_non_writable_inputs_and_records_not_started(self):
        from contextlib import redirect_stderr
        from haejo import cli

        path = Path(self.store.path, 'strict_flow.json')
        raw = {'schema': 4, 'name': 'strict_flow', 'target': 'com.apple.calculator',
               'params': {'label': 'ok', 'required': None, 'derived': '0', 'table': '0', 'captured': '0'},
               'literal_params': {'fixed': 'owned'}, 'derived': {'derived': '1'}, 'tables': {'table': {}},
               'steps': [{'action': 'read', 'selector': {'identifier': '{{label}}'},
                          'captures': [{'name': 'captured'}]}]}
        path.write_text(json.dumps(raw), encoding='utf-8')
        with patch.object(L, '_readiness', return_value={}):
            inspected = L.detail('strict_flow', self.store)['flow']
        self.assertTrue(inspected['ok'], inspected)
        self.assertEqual(['label', 'required'], inspected['strict_run_parameters'])
        impossible = {**raw, 'params': {**raw['params'], 'derived': None}}
        path.write_text(json.dumps(impossible), encoding='utf-8')
        with patch.object(L, '_readiness', return_value={}):
            self.assertNotIn('strict_run_parameters', L.detail('strict_flow', self.store)['flow'])
        path.write_text(json.dumps(raw), encoding='utf-8')
        receipt = Path(self.folder).resolve() / 'receipt.json'
        args = [str(path), '--flow-sha256', inspected['content_sha256'], '--strict-params']
        with (patch.object(cli, '_run_flow') as run, patch.object(cli, '_make_driver') as driver):
            rejected = [['-p', f'{name}=PRIVATE_PARAMETER', '-p', 'required=value']
                        for name in ('typo', 'fixed', 'derived', 'table', 'captured', '__tables__')]
            rejected.append(['-p', 'required=value', '--param', 'required=PRIVATE_PARAMETER'])
            for flags in rejected:
                with self.subTest(flags=flags), redirect_stderr(io.StringIO()) as stderr:
                    self.assertEqual(2, cli._dispatch_command('run', args + flags + ['--receipt', str(receipt)]))
                    self.assertIn('invalid_parameters', stderr.getvalue())
                    self.assertNotIn('PRIVATE_PARAMETER', stderr.getvalue())
                    self.assertEqual({'schema': 1, 'flow_sha256': inspected['content_sha256'],
                                      'outcome': 'not_started', 'effect': 'not_started',
                                      'reason': 'invalid_parameters'}, json.loads(receipt.read_bytes()))
                    receipt.unlink()
            with redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(2, cli._dispatch_command('run', args))
                self.assertIn('invalid_parameters', stderr.getvalue())
            run.assert_not_called()
            driver.assert_not_called()

    def test_strict_run_rejects_malformed_pairs_before_option_stripping(self):
        from contextlib import redirect_stderr
        from haejo import cli

        path = str(Path(self.store.path, 'calc_arith.json'))
        journal = str(Path(self.folder).resolve())
        cases = [(path, '--flow-sha256', 'a' * 64, *flags) for flags in (
            ('-p', '--strict-params', 'a=12'),
            ('--strict-params', '-p', '--task', 'new', 'a=12'),
            ('--strict-params', '--param', '--journal-dir', journal, 'a=12'),
            ('--strict-params', '--receipt', '--journal-dir', journal, str(Path(journal) / 'receipt.json')),
            ('--document', '--strict-params', '/tmp/owned-document'),
            ('--strict-params', '-p', 'a=12', '--param', 'a=12'),
            ('--strict-params', '-p'), ('--strict-params', '-p', 'a'), ('--strict-params', '-p', '=value'),
            ('--strict-params', '--param=a=12'), ('--strict-params', '-p=a=12'),
            ('--strict-params', '--auto-repair', 'codex'), ('--strict-params', '--auto-repair=codex'),
            ('--strict-params', '--strict-params'), ('--strict-params=true',),
        )]
        cases.extend((path, '--strict-params', *flags) for flags in (
            (), ('--flow-sha25', 'a' * 64), ('--flow-sha256', 'malformed'),
            ('--flow-sha256', '-p', 'a=12', 'a' * 64),
        ))
        with (patch.object(cli, '_task_binding') as bind, patch.object(cli, '_run_file') as run,
              patch.object(cli, '_make_driver') as driver):
            entries = {'main': lambda args: cli.main(['run', *args]),
                       'dispatch': lambda args: cli._dispatch('run', list(args)),
                       'command': lambda args: cli._dispatch_command('run', list(args))}
            for args in cases:
                for entry, dispatch in entries.items():
                    with self.subTest(args=args, entry=entry), redirect_stderr(io.StringIO()) as stderr:
                        self.assertEqual(2, dispatch(args))
                        self.assertIn('invalid_parameters', stderr.getvalue())
            bind.assert_not_called()
            run.assert_not_called()
            driver.assert_not_called()
        self.assertFalse(Path(journal, 'receipt.json').exists())

    def test_run_help_describes_opt_in_strict_params(self):
        from haejo import cli

        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(0, cli.main(['run', '--help', '--example']))
        self.assertIn('--strict-params requires --flow-sha256', stdout.getvalue())
        self.assertEqual('com.apple.calculator', json.loads(stdout.getvalue().splitlines()[-1])['target'])

    def test_preflight_leaves_parameterized_and_unavailable_targets_inspectable(self):
        with patch.object(L.sys, 'platform', 'darwin'), \
                patch('haejo.session.lock_state') as lock, \
                patch('haejo.app_launch.NativeLaunchBackend') as backend:
            self.assertEqual('parameterized_target', L._readiness('{{apps[choice]}}')['reason'])
            self.assertEqual('unsupported_target', L._readiness('ios:safari')['reason'])
            lock.assert_not_called()
            lock.return_value = {'on_console': True, 'locked': True, 'login_done': False}
            result = L.detail('calc_arith', self.store)['flow']['readiness']
            self.assertEqual(('blocked', 'screen_locked'), (result['status'], result['reason']))
            lock.return_value = {'on_console': True, 'locked': None, 'login_done': True}
            self.assertEqual('console_unavailable', L._readiness('TextEdit')['reason'])
            backend.assert_not_called()
            lock.return_value = {'on_console': True, 'locked': False, 'login_done': True}
            backend.side_effect = ImportError('private native error')
            flow = L.detail('calc_arith', self.store)['flow']
            self.assertTrue(flow['ok'])
            self.assertEqual('target_resolution_unavailable', flow['readiness']['reason'])
            self.assertNotIn('private native error', json.dumps(flow))
        with patch.object(L.sys, 'platform', 'linux'):
            self.assertEqual('unsupported_platform', L._readiness('TextEdit')['reason'])

    def test_set_keeps_unmodelled_fields_and_types(self):
        path = Path(self.store.path, 'calc_arith.json')
        raw = json.loads(path.read_text()); raw['x_note'] = 'kept'; raw['params']['n'] = 3
        path.write_text(json.dumps(raw))
        result = L.set_fields('calc_arith', params={'a': '99', 'n': '7', 'b': ''},
                              intents=['계산기로 {{a}} 곱하기 {{b}}', '계산기로 {{a}} 곱하기 {{b}}'], store=self.store)
        saved = json.loads(path.read_text())
        self.assertEqual('kept', saved['x_note'])
        self.assertEqual(('99', 7, None), (saved['params']['a'], saved['params']['n'], saved['params']['b']))
        self.assertEqual(['계산기로 {{a}} 곱하기 {{b}}'], result['flow']['intents'])

    def test_edits_that_name_nothing_are_refused_unchanged(self):
        before = Path(self.store.path, 'calc_arith.json').read_text()
        for kwargs, code in (({'params': {'zz': '1'}}, 'unknown_parameter'),
                             ({'intents': ['{{nope}} 해줘']}, 'invalid_intents')):
            with self.assertRaises(L.LibraryError) as caught:
                L.set_fields('calc_arith', store=self.store, **kwargs)
            self.assertEqual(code, caught.exception.code)
        self.assertEqual(before, Path(self.store.path, 'calc_arith.json').read_text())

    def test_guarded_set_refuses_stale_revision_without_changing_bytes(self):
        path = Path(self.store.path, 'calc_arith.json')
        first = L.detail('calc_arith', self.store)['flow']['content_sha256']
        result = L.set_fields('calc_arith', params={'a': '32'}, expected_sha256=first,
                              store=self.store)['flow']
        self.assertNotEqual(first, result['content_sha256'])
        newer = path.read_bytes()
        with self.assertRaises(L.LibraryError) as caught:
            L.set_fields('calc_arith', params={'a': '99'}, expected_sha256=first,
                         store=self.store)
        self.assertEqual('flow_changed', caught.exception.code)
        self.assertEqual(newer, path.read_bytes())
        accepted = L.set_fields('calc_arith', params={'b': '5'}, store=self.store)['flow']
        self.assertEqual(('32', '5'), (accepted['params']['a'], accepted['params']['b']))

    def test_guarded_set_cli_validates_flag_and_reports_conflict(self):
        path = Path(self.store.path, 'calc_arith.json')
        first = L.detail('calc_arith', self.store)['flow']['content_sha256']
        base = ['set', 'calc_arith', '-p', 'a=99', '--json']

        def run(args):
            output = io.StringIO()
            with redirect_stdout(output):
                code = L.main(base + args)
            return code, json.loads(output.getvalue())

        with patch('haejo.store.default_directory', return_value=self.store.path):
            original = path.read_bytes()
            for args in (['--expected-sha256'], ['--expected-sha256', 'z' * 64],
                         ['--expected-sha256', first, '--expected-sha256', first]):
                with self.subTest(args=args):
                    code, result = run(args)
                    self.assertEqual((2, 'invalid_flow_digest'), (code, result['error']))
                    self.assertEqual(original, path.read_bytes())
            code, result = run(['--expected-sha256', first.upper()])
            self.assertEqual((0, '99'), (code, result['flow']['params']['a']))
            newer = path.read_bytes()
            code, result = run(['--expected-sha256', first])
            self.assertEqual((1, 'flow_changed'), (code, result['error']))
            self.assertEqual(newer, path.read_bytes())

    def test_saved_flow_with_a_bom_reads_and_edits_with_a_digest_of_its_bytes(self):
        # Windows PowerShell 5 writes UTF-8 with a BOM; the digest covers the bytes as written.
        path = Path(self.store.path, f'{KOREAN}.json')
        written = b'\xef\xbb\xbf' + path.read_bytes()
        path.write_bytes(written)
        digest = hashlib.sha256(written).hexdigest()
        entry = L.detail(KOREAN, self.store, regular=True)['flow']
        self.assertEqual((True, digest), (entry['ok'], entry['content_sha256']))
        without_bom = hashlib.sha256(written[3:]).hexdigest()
        with self.assertRaises(L.LibraryError) as caught:
            L.set_fields(KOREAN, params={'a': '99'}, expected_sha256=without_bom, store=self.store)
        self.assertEqual('flow_changed', caught.exception.code)
        self.assertEqual(written, path.read_bytes())
        output = io.StringIO()
        with patch('haejo.store.default_directory', return_value=self.store.path), redirect_stdout(output):
            code = L.main(['set', KOREAN, '-p', 'a=7', '--intent', '한글 {{a}} 해줘',
                           '--expected-sha256', digest, '--json'])
        result = json.loads(output.getvalue())
        self.assertEqual((0, '7', ['한글 {{a}} 해줘']),
                         (code, result['flow']['params']['a'], result['flow']['intents']))
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), result['flow']['content_sha256'])
        source = Path(self.folder, 'bom-import.json')
        source.write_bytes(written)
        self.assertTrue(L.import_file(str(source), name='bom_import', store=self.store)['ok'])

    def test_concurrent_guarded_sets_from_one_baseline_allow_one_writer(self):
        first = L.detail('calc_arith', self.store)['flow']['content_sha256']
        start = Barrier(2)

        def save(value):
            start.wait(timeout=5)
            try:
                result = L.set_fields('calc_arith', params={'a': value}, expected_sha256=first,
                                      store=self.store)
            except L.LibraryError as exc:
                return exc.code, value
            return 'saved', result['flow']['params']['a']

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = dict(executor.map(save, ('99', '100')))
        self.assertEqual({'saved', 'flow_changed'}, outcomes.keys())
        current = L.detail('calc_arith', self.store)['flow']
        self.assertEqual(outcomes['saved'], current['params']['a'])

    def test_remove_and_rename_wait_for_an_in_progress_save(self):
        for command in ('remove', 'rename'):
            with self.subTest(command=command):
                seed(self.store.path, ['calc_arith'])
                digest = L.detail('calc_arith', self.store)['flow']['content_sha256']
                writing, release, mutation_started, mutation_finished = Event(), Event(), Event(), Event()
                commit = L._commit

                def pause_save(path, raw, **kwargs):
                    if Path(path).name == 'calc_arith.json':
                        writing.set()
                        if not release.wait(5):
                            raise AssertionError('save did not reach the release checkpoint')
                    return commit(path, raw, **kwargs)

                def mutate():
                    mutation_started.set()
                    try:
                        if command == 'remove':
                            return L.remove('calc_arith', self.store)
                        return L.rename('calc_arith', 'calc_renamed', self.store)
                    finally:
                        mutation_finished.set()

                with patch.object(L, '_commit', side_effect=pause_save), ThreadPoolExecutor(max_workers=2) as executor:
                    saving = executor.submit(L.set_fields, 'calc_arith', params={'a': '99'},
                                             expected_sha256=digest, store=self.store)
                    try:
                        self.assertTrue(writing.wait(5))
                        mutation = executor.submit(mutate)
                        self.assertTrue(mutation_started.wait(5))
                        self.assertFalse(mutation_finished.wait(0.1), 'The mutation overlapped the paused save')
                    finally:
                        release.set()
                    self.assertTrue(saving.result(timeout=5)['ok'])
                    self.assertTrue(mutation.result(timeout=5)['ok'])
                self.assertFalse(Path(self.store.path, 'calc_arith.json').exists())
                if command == 'rename':
                    self.assertEqual('99', L.detail('calc_renamed', self.store)['flow']['params']['a'])

    def test_rename_and_import_return_their_own_committed_revision(self):
        source = Path(self.folder, 'incoming')
        seed(source, ['calc_arith'])
        source = source / 'calc_arith.json'
        for command in ('rename', 'import'):
            with self.subTest(command=command):
                seed(self.store.path, ['calc_arith'])
                target = 'calc_renamed' if command == 'rename' else 'calc_arith'
                waiting, release, next_started, next_finished = Event(), Event(), Event(), Event()
                detail = L.detail

                def pause_first_receipt(name, store, **options):
                    if name == target and not waiting.is_set():
                        waiting.set()
                        if not release.wait(15):
                            raise AssertionError('mutation did not reach the release checkpoint')
                    return detail(name, store, **options)

                def change_library():
                    if command == 'rename':
                        return L.rename('calc_arith', target, self.store)
                    return L.import_file(str(source), name=target, force=True, store=self.store)

                def update_after_commit():
                    next_started.set()
                    try:
                        if command == 'rename':
                            return L.remove(target, self.store)
                        return L.set_fields(target, params={'a': '99'}, store=self.store)
                    finally:
                        next_finished.set()

                with (patch.object(L, 'detail', side_effect=pause_first_receipt),
                      patch.object(L, '_readiness', return_value={}),
                      ThreadPoolExecutor(max_workers=2) as executor):
                    first = executor.submit(change_library)
                    try:
                        self.assertTrue(waiting.wait(15))
                        second = executor.submit(update_after_commit)
                        self.assertTrue(next_started.wait(15))
                        self.assertFalse(next_finished.wait(0.1), 'A later mutation ran before the receipt was read')
                    finally:
                        release.set()
                    receipt = first.result(timeout=15)['flow']
                    self.assertTrue(second.result(timeout=15)['ok'])
                self.assertEqual(target, receipt['name'])
                self.assertNotEqual('99', receipt['params']['a'])
                if command == 'import':
                    self.assertEqual('99', L.detail(target, self.store)['flow']['params']['a'])

    def test_rename_remove_and_names(self):
        L.rename('calc_arith', 'calc_mul2', self.store)
        self.assertEqual('calc_mul2', json.loads(Path(self.store.path, 'calc_mul2.json').read_text())['name'])
        self.assertFalse(Path(self.store.path, 'calc_arith.json').exists())
        for bad in ('bad/name', '../x', '', 'a' * 81, 'a.b'):
            with self.assertRaises(L.LibraryError):
                L.rename('calc_mul2', bad, self.store)
        with self.assertRaises(L.LibraryError) as caught:
            L.rename('calc_mul2', 'textedit_save_as', self.store)
        self.assertEqual('flow_exists', caught.exception.code)
        L.remove('calc_mul2', self.store)
        self.assertFalse(Path(self.store.path, 'calc_mul2.json').exists())

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'named pipes require POSIX')
    def test_set_and_rename_refuse_fifos_without_holding_the_library_lock(self):
        os.mkfifo(Path(self.store.path, 'unexpected_pipe.json'))
        for edit in (lambda: L.set_fields('unexpected_pipe', params={'a': '99'}, store=self.store),
                     lambda: L.rename('unexpected_pipe', 'other_name', self.store)):
            with self.assertRaises(L.LibraryError) as caught:
                edit()
            self.assertEqual('invalid_flow', caught.exception.code)
        changed = L.set_fields('calc_arith', params={'a': '99'}, store=self.store)
        self.assertEqual('99', changed['flow']['params']['a'])

    def test_bundled_flows_are_read_only(self):
        bundled = os.path.join(self.folder, 'bundled')
        seed(bundled, ['calendar_today'])
        store = FlowStore(self.store.path, builtin_path=bundled)
        entry = L.detail('calendar_today', store)['flow']
        self.assertEqual(('builtin', False), (entry['source'], entry['editable']))
        for call in (lambda: L.remove('calendar_today', store),
                     lambda: L.rename('calendar_today', 'x', store),
                     lambda: L.set_fields('calendar_today', intents=[], store=store)):
            with self.assertRaises(L.LibraryError) as caught:
                call()
            self.assertEqual('flow_read_only', caught.exception.code)

    def test_save_refuses_overwrite_and_invalid_files(self):
        source = Path(self.folder, 'mine.json')
        seed(self.folder, ['finder_open_folder'])
        raw = json.loads(Path(self.folder, 'finder_open_folder.json').read_text()); raw['name'] = 'mine'
        source.write_text(json.dumps(raw))
        self.assertEqual('mine', L.import_file(str(source), store=self.store)['flow']['name'])
        with self.assertRaises(L.LibraryError) as caught:
            L.import_file(str(source), store=self.store)
        self.assertEqual('flow_exists', caught.exception.code)
        L.import_file(str(source), name='other', store=self.store)
        Path(self.folder, 'bad.json').write_text('{"name": "bad", "steps": "no"}')
        with self.assertRaises(L.LibraryError) as caught:
            L.import_file(str(Path(self.folder, 'bad.json')), store=self.store)
        self.assertEqual('invalid_flow', caught.exception.code)
        self.assertFalse(Path(self.store.path, 'bad.json').exists())

    def test_json_cli_reports_errors_as_codes(self):
        import haejo.store as store_module
        original = store_module.default_directory
        store_module.default_directory = lambda: self.store.path
        try:
            out = io.StringIO()
            with redirect_stdout(out):
                code = L.main(['show', 'missing', '--json'])
            self.assertEqual((1, 'flow_not_found'), (code, json.loads(out.getvalue())['error']))
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(0, L.main(['--json']))
            self.assertEqual(3, len(json.loads(out.getvalue())['flows']))
        finally:
            store_module.default_directory = original

    def test_subcommand_help_does_not_read_or_save_flows(self):
        from haejo import cli
        with patch.object(L, 'detail') as detail, patch.object(L, 'import_file') as save:
            for verb in ('show', 'save'):
                for flag in ('-h', '--help'):
                    with self.subTest(verb=verb, flag=flag), redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(0, cli.main(['flows', verb, flag]))
                        self.assertIn(f'haejo flows {verb} <', out.getvalue())
            detail.assert_not_called()
            save.assert_not_called()


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'AppKit required')
class FlowPageTests(unittest.TestCase):
    def test_page_shows_the_next_step_whole(self):
        """A failed run: the guidance fits, and Return does not repeat an input."""
        from haejo.failure_guidance import _RETRY, _WORDS
        self.assertEqual(['not_started'], [key for key, words in _RETRY.items() if '다시 실행해도 돼요' in words])
        self.assertIn(f'static let safeWords = "{_RETRY["not_started"]}"', (ROOT / 'setup/ActivityCenter.swift').read_text())
        cause, todo = max(_WORDS.values(), key=lambda pair: len(''.join(pair)))
        # Twice the longest advice, so any fixed line limit cuts it.
        longest = '다음에 할 일: ' + ' '.join([cause, todo, _RETRY['earlier']] * 2)
        safe = f'다음에 할 일: 화면이 잠겨 있어요. {_RETRY["not_started"]}'
        record = "failed: {'status': 'error', 'detail': '" + '화면에 있는 것 ' * 100 + "'}"
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder); (folder / 'product/Logs').mkdir(parents=True)
            for name, lines in (('sent', [record, longest]), ('safe', [record, safe]), ('mixed', [longest, record, safe]),
                                ('long', ['x' * 70000, record, longest]), ('bare', ['Traceback']),
                                ('unverified', ['unverified — 변경 완료를 확인할 수 없습니다.', record, longest])):
                (folder / name).write_text('\n'.join(lines) + '\n')
            (folder / 'longest').write_text(longest)
            (folder / 'ActivityCenter.swift').write_text((ROOT / 'setup/ActivityCenter.swift').read_text().replace('private ', ''))
            (folder / 'main.swift').write_text(r'''
import AppKit
let app=NSApplication.shared; app.setActivationPolicy(.prohibited)
let W=CommandLine.arguments[1]; var mode="sent", names=["one","two"], locked=false, ran=0
func file(_ n:String)->String { try! String(contentsOfFile:W+"/"+n, encoding:.utf8) }
func flow(_ n:String)->[String:Any] { ["name":n,"target":"com.apple.finder","ok":true,"editable":true,"path":W+"/"+n+".json","content_sha256":String(repeating:"a",count:64),"readiness":["status":locked ? "blocked" : "available","reason":locked ? "screen_locked" : "target_running","target_state":"running"]] }
let page=FlowLibraryPage(runner:{ args in
  if args.first == "run" { ran += 1; if mode=="throws" { throw NSError(domain:"x",code:1) }; return (mode=="ok" ? 0 : 1, Data((mode=="ok" ? "done" : file(mode)).utf8)) }
  let object:[String:Any] = args[1]=="show" ? ["ok":true,"flow":flow(args[2])] : args[1]=="set" ? ["ok":true,"flow":flow(args[2])] : args[1]=="rm" ? { names.removeAll { $0==args[2] }; return ["ok":true] }() : args[1]=="rename" ? { names=names.map { $0==args[2] ? args[3] : $0 }; return ["ok":true,"flow":flow(args[3])] }() : ["ok":true,"store":W,"flows":names.map(flow)]
  return (0, try JSONSerialization.data(withJSONObject:object))
})
func check(_ ok:Bool,_ what:String,line:Int=#line){ if !ok { print("FAILED line \(line): \(what) | \(page.status.stringValue.prefix(300))"); exit(1) } }
func pump(_ until:()->Bool){ let end=Date().addingTimeInterval(20); while !until() && Date()<end { RunLoop.main.run(until:Date().addingTimeInterval(0.02)) } }
let center=ActivityCenter(store:ActivityStore(root:URL(fileURLWithPath:W+"/product")),refreshAutomatically:true,flowPage:page)
center.presentFlows(); center.window!.setContentSize(NSSize(width:900,height:600))
pump { page.current?.name=="one" && !page.busy }
func button(_ id:String)->NSButton? { var found:NSButton?; func walk(_ v:NSView){ if let b=v as? NSButton,b.accessibilityIdentifier()=="haejo.flows."+id { found=b }; v.subviews.forEach(walk) }; walk(center.window!.contentView!); return found }
func run(_ m:String){ mode=m; page.runFlow(); pump { !page.running && !page.busy }; center.window!.contentView!.layoutSubtreeIfNeeded() }
func shown(_ id:String)->Bool { guard let b=button(id) else { return false }; return !b.isHiddenOrHasHiddenAncestor && b.frame.width>=b.intrinsicContentSize.width-1 }
func whole()->Bool { let f=page.status; f.maximumNumberOfLines=0; return f.frame.height+1 >= f.cell!.cellSize(forBounds:NSRect(x:0,y:0,width:f.bounds.width,height:10000)).height }

check(shown("run") && shown("reveal") && shown("rename") && shown("remove"),"buttons fit the smallest window")
check(button("run")!.keyEquivalent=="","Return never runs a flow")
for m in ["sent","long"] {
  run(m)
  check(page.status.stringValue.hasSuffix(file("longest")) && !page.status.stringValue.contains("failed:"),"guidance only")
  check(whole(),"guidance is not cut"); check(center.window!.frame.width<=901 && center.window!.contentView!.frame.height<=601,"window did not grow")
  check(button("run")!.keyEquivalent=="" && button("run")!.isEnabled,"a click can still run it")
  check(shown("open-app") && button("open-app")!.keyEquivalent=="\r" && button("open-app")!.title.contains("Finder"),"open the app")
  check(shown("failure-log") && page.failure!.log.contains("failed: {"),"record is reachable")
}
func key(_ id:String)->String { button(id)?.keyEquivalent ?? "?" }
func pick(_ n:String){ page.table.selectRowIndexes(IndexSet(integer:page.filtered.firstIndex { $0.name==n }!),byExtendingSelection:false); pump { page.current?.name==n && !page.busy && !page.running } }
func search(_ q:String){ page.search.stringValue=q; page.applyFilter(); pump { !page.busy } }
func warned(_ what:String,line:Int=#line){ check(page.status.stringValue.hasSuffix(file("longest")) && key("run")=="" && key("open-app")=="\r",what,line:line) }
page.saveFields(); pump { page.status.stringValue.contains("저장했어요") && !page.busy }
check(page.failureRow.isHidden && key("open-app")=="","a later message takes the failure's buttons away")
// The warning belongs to the flow: it is there again whenever the flow is.
pick("two"); check(page.status.stringValue.isEmpty && page.failureRow.isHidden && key("open-app")=="","another flow starts clean")
pick("one"); warned("back from another flow")
search("nothing"); check(page.current==nil && page.status.stringValue.isEmpty,"empty search"); search(""); warned("back from an empty search")
search("two"); check(page.current?.name=="two" && page.status.stringValue.isEmpty,"searched another flow"); search(""); pick("one"); warned("back from a search")
// A later run that sent nothing does not undo what the earlier one sent.
run("safe"); check(key("open-app")=="\r" && page.status.stringValue.contains("앞선 실행에서") && !page.status.stringValue.contains("다시 실행해도 돼요"),"earlier input is remembered")
run("throws"); check(page.status.stringValue.contains("앞선 실행에서"),"a runner error keeps the warning")
// The check before a run refuses it: nothing runs, and the warning stays.
let before=ran; locked=true; run("ok"); locked=false
check(ran==before && page.status.stringValue.contains("잠겨") && page.status.stringValue.contains("앞선 실행에서") && key("open-app")=="\r" && shown("failure-log"),"a refused run keeps the warning and its buttons")
check(page.failureLogTitle=="마지막으로 실행한 기록","the log is the last run's, not the refused one's")
pick("two"); pick("one"); check(page.status.stringValue.contains("앞선 실행에서"),"and it is there on return")
page.rename("one", to:"uno"); pump { page.status.stringValue.contains("바꿨어요") && !page.busy }; check(page.unchecked["uno"] != nil && page.unchecked["one"]==nil,"renaming keeps the warning")
page.rename("uno", to:"one"); pump { page.current?.name=="one" && !page.busy }
// Another flow is removed and this one is picked for the user: still warned.
names=["one","aaa"]; page.reload(); pump { page.flows.count==2 && !page.busy }; pick("aaa")
page.remove("aaa"); pump { page.current?.name=="one" && !page.busy }
check(page.status.stringValue.contains("삭제했어요") && page.status.stringValue.contains("앞선 실행에서") && key("open-app")=="\r","a removal does not hide the warning")
names=["one","two"]; page.reload(); pump { page.flows.count==2 && !page.busy }; pick("two"); pick("one")
run("ok"); check(page.failureRow.isHidden && page.status.stringValue.contains("완료") && page.unchecked.isEmpty,"success clears the failure")
run("safe"); check(page.unchecked.isEmpty && key("open-app")=="" && shown("open-app") && page.status.stringValue.contains("다시 실행해도 돼요"),"safe to repeat")
run("mixed"); check(page.unchecked["one"] != nil,"one unsafe line is enough"); run("ok")
run("bare"); check(page.status.stringValue.contains("Traceback") && page.unchecked["one"] != nil,"no guidance is not safe"); run("ok")
run("unverified"); check(page.status.stringValue.hasPrefix("one 결과를 확인하지 못함") && page.unchecked["one"] != nil,"unknown is not called failed"); run("ok")
// A run that ends after another flow was picked: Return acts on neither.
for m in ["safe","sent"] {
  pick("two"); mode=m; page.runFlow(); pick("one")
  check(page.status.stringValue.hasPrefix("two 실패") && key("run")=="" && key("open-app")=="","late failure names its flow")
}
pick("two"); warned("the late failure is still there")
// Its guidance and this flow's own warning are both read whole.
pick("one"); run("bare"); check(page.status.maximumNumberOfLines==4,"raw output is cut")
pick("two"); mode="sent"; page.runFlow(); pick("one")
check(page.status.stringValue.hasPrefix("two 실패") && page.status.stringValue.contains("Traceback") && page.status.maximumNumberOfLines==0,"two messages are not cut")
print("flow-failure-pass")
''')
            built = subprocess.run(['swiftc', 'ActivityCenter.swift', 'main.swift', '-o', 'check'], cwd=folder, capture_output=True, text=True, timeout=180)
            self.assertEqual(0, built.returncode, built.stderr)
            result = subprocess.run([str(folder / 'check'), str(folder)], capture_output=True, text=True, timeout=120)
            self.assertIn('flow-failure-pass', result.stdout, result.stderr)

    def test_page_drives_the_real_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder); lib = folder / 'lib'; (folder / 'product/Logs').mkdir(parents=True)
            seed(lib, ['calc_arith', 'textedit_save_as', 'finder_open_folder'])
            (lib / 'broken_one.json').write_text('{"broken": ')
            (folder / 'run.py').write_text(
                'import sys\nsys.path.insert(0, %r)\nimport haejo.store as s\n'
                's.default_directory = lambda: %r\ns.builtin_directory = lambda: None\n'
                'from pathlib import Path\nfrom haejo import flow_library as library\n'
                'library._readiness = lambda target: (dict(status="blocked", reason="screen_locked", target_state="unknown")\n'
                '    if Path(%r).exists() else dict(status="available", reason="target_running", target_state="running"))\n'
                'sys.exit(library.main(sys.argv[1:]))\n' %
                (str(ROOT), str(lib), str(folder / 'screen-locked')))
            (folder / 'ActivityCenter.swift').write_text((ROOT / 'setup/ActivityCenter.swift').read_text().replace('private ', ''))
            (folder / 'main.swift').write_text(r'''
import AppKit
let app=NSApplication.shared; app.setActivationPolicy(.prohibited)
let W=CommandLine.arguments[1], python=CommandLine.arguments[2]
var replays:[[String]]=[]
let releaseDetail = DispatchSemaphore(value: 0)
let delayFile = URL(fileURLWithPath: W + "/delay-detail")
let page=FlowLibraryPage(runner:{ args in
  if args.first == "run" { replays.append(args); return (0, Data("  done — 결과: 418\n".utf8)) }
  if args.prefix(3).elementsEqual(["flows", "show", "finder_open_folder"]),
     FileManager.default.fileExists(atPath: delayFile.path) {
      try FileManager.default.removeItem(at: delayFile)
      _ = releaseDetail.wait(timeout: .now() + 5)
  }
  let p=Process(); p.executableURL=URL(fileURLWithPath:python); p.arguments=["-I",W+"/run.py"]+Array(args.dropFirst())
  let o=Pipe(); p.standardOutput=o; try p.run(); let d=o.fileHandleForReading.readDataToEndOfFile(); p.waitUntilExit(); return (p.terminationStatus,d)
})
func pump(_ until:()->Bool){ let end=Date().addingTimeInterval(30); while !until() && Date()<end { RunLoop.main.run(until:Date().addingTimeInterval(0.05)) } }
let center=ActivityCenter(store:ActivityStore(root:URL(fileURLWithPath:W+"/product")),refreshAutomatically:true,flowPage:page)
center.presentFlows()
pump { page.current != nil && !page.busy }
assert(page.flows.count==4 && page.flows.last!.name=="broken_one" && !page.flows.last!.ok)
assert(page.split.subviews[0].frame.width>=240)
try! Data().write(to: delayFile)
page.search.stringValue="finder_open_folder"; page.applyFilter()
page.search.stringValue="no-match"; page.applyFilter()
releaseDetail.signal()
pump { !page.busy }
assert(page.current == nil && page.filtered.isEmpty && page.actionButtons.isEmpty,
       "An older detail request restored actions after the search became empty")
page.search.stringValue="save_as"; page.applyFilter(); pump { page.current?.name=="textedit_save_as" && !page.busy }
assert(page.current!.consequential==1 && page.current!.shadowed)
page.search.stringValue="calc_arith"; page.applyFilter(); pump { page.current?.name=="calc_arith" && !page.busy }
let rootView = center.window!.contentView!
center.window!.setContentSize(NSSize(width: 900, height: 600))
rootView.layoutSubtreeIfNeeded()
page.split.setPosition(page.split.bounds.width - 300 - page.split.dividerThickness, ofDividerAt: 0)
rootView.layoutSubtreeIfNeeded()
page.layoutDetail()
let detailViewport = (page.split.subviews[1] as! NSScrollView).contentView
assert(detailViewport.bounds.width <= 301)
for control in page.actionButtons.map({ $0 as NSControl }) + page.paramFields.values.map({ $0 as NSControl }) {
    let frame = control.convert(control.bounds, to: detailViewport)
    assert(frame.minX >= 0 && frame.maxX <= detailViewport.bounds.maxX + 1,
           "Flow control is clipped at minimum width: \(frame)")
}
let runButton = page.actionButtons.first { $0.accessibilityIdentifier() == "haejo.flows.run" }!
assert(runButton.keyEquivalent.isEmpty, "Return in an editor must not launch a Flow")
let calculatorRow = page.table.selectedRow
page.table.deselectAll(nil)
assert(page.table.selectedRow == -1 && page.current == nil && page.actionButtons.isEmpty,
       "Deselection left an old Flow actionable")
assert(page.detail.arrangedSubviews.contains { ($0 as? NSTextField)?.stringValue == "Flow를 선택하세요" })
page.runFlow()
assert(!page.running && replays.isEmpty)
page.table.selectRowIndexes(IndexSet(integer: calculatorRow), byExtendingSelection: false)
pump { page.current?.name=="calc_arith" && !page.busy }
let activeInput = page.paramFields["a"]!
assert(center.window!.makeFirstResponder(activeInput))
activeInput.currentEditor()!.string = "99"
assert(page.parameterArguments().contains("a=99"), "Run ignored the active editor")
assert(page.saveArguments().contains("a=99"), "Save ignored the active editor")
let digest = page.current!.contentDigest
assert(digest.count == 64)
assert(page.runArguments(confirmed:false)==["run",W+"/lib/calc_arith.json","--flow-sha256",digest,"-p","a=99","-p","b=34","-p","op=*","--helper"])
assert(page.current?.steps.contains(where: { !$0.verification.isEmpty }) == true)
let reviewSteps = (1...7).map { FlowStepSummary(index: $0, action: "click", label: "검토 \($0)", reason: "변경 \($0)", consequential: true) }
let reviewAlert = page.confirmation(for: "fixture", steps: reviewSteps)
let reviewScroll = reviewAlert.accessoryView as! NSScrollView
let reviewText = reviewScroll.documentView as! NSTextView
assert(reviewAlert.informativeText.contains("7개") && !reviewText.isEditable)
assert(reviewText.string.split(separator: "\n").count == 7 && reviewText.string.contains("검토 7"))
let lockFile = URL(fileURLWithPath:W+"/screen-locked")
try! Data().write(to:lockFile)
page.runFlow(); pump { !page.running && page.status.stringValue.contains("잠겨") }
assert(replays.isEmpty && page.current?.readiness?.status=="blocked")
assert(page.paramFields["a"]?.stringValue=="99")
try! FileManager.default.removeItem(at:lockFile)
page.runFlow(); pump { !page.running && page.status.stringValue.contains("완료") }
assert(replays.count==1 && page.status.stringValue.contains("418"))
assert(replays[0].contains("a=99"))
assert(center.window!.makeFirstResponder(nil))
page.paramFields["b"]!.stringValue=""; page.runFlow(); assert(page.status.stringValue.contains("b") && replays.count==1)
page.paramFields["b"]!.stringValue="34"
page.intentsView.string="계산기로 {{a}} 곱하기 {{b}}\n"
page.saveFields(); pump { page.status.stringValue.contains("저장했어요") && !page.busy }
assert(page.current!.params.first{ $0.0=="a" }!.1=="99" && page.current!.intents==["계산기로 {{a}} 곱하기 {{b}}"])
page.intentsView.string="{{nope}} 해줘"; page.saveFields(); pump { page.status.stringValue.contains("입력값이어야") && !page.busy }
page.rename("calc_arith", to:"calc_mul2"); pump { page.current?.name=="calc_mul2" && !page.busy }
assert(FileManager.default.fileExists(atPath:W+"/lib/calc_mul2.json") && !FileManager.default.fileExists(atPath:W+"/lib/calc_arith.json"))
page.rename("calc_mul2", to:"bad/name"); pump { page.status.stringValue.contains("이름에는") && !page.busy }
center.presentFlows(); page.remove("calc_mul2"); pump { page.status.stringValue.contains("삭제했어요") && !page.busy && page.flows.count==3 }
assert(!FileManager.default.fileExists(atPath:W+"/lib/calc_mul2.json"))
try! center.snapshot(to:URL(fileURLWithPath:W+"/shot"),flowsPage:true)
print("flow-page-pass")
''')
            built = subprocess.run(['swiftc', 'ActivityCenter.swift', 'main.swift', '-o', 'check'], cwd=folder, capture_output=True, text=True, timeout=180)
            self.assertEqual(0, built.returncode, built.stderr)
            result = subprocess.run([str(folder / 'check'), str(folder), sys.executable], capture_output=True, text=True, timeout=120)
            self.assertEqual(0, result.returncode, result.stderr + result.stdout)
            self.assertIn('flow-page-pass', result.stdout)
            self.assertTrue((folder / 'shot/app.png').is_file())


if __name__ == '__main__':
    unittest.main()
