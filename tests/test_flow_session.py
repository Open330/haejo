"""A session reuses only its driver, accepts one bounded flow and closes it."""
try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
import contextlib
import io
import json
import os
from pathlib import Path
import pty
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from haejo.command_help import calculator_example
from haejo.flow_session import run_session, read_flow_line, flow_input_mode
from tests.test_flow_safety_defaults import Calculator


class FlowSessionTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == 'win32', 'ordinary signed app-wide macOS session')
    def test_outcome_receipt_rejects_ambiguous_options_and_unsafe_paths_before_driver(self):
        from haejo import cli
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            private = root / 'private'
            private.mkdir(mode=0o700)
            loose = root / 'loose'
            loose.mkdir(mode=0o755)
            loose.chmod(0o755)
            alias = root / 'alias'
            alias.symlink_to(private, target_is_directory=True)
            occupied = private / 'occupied'
            occupied.write_text('keep')
            link = private / 'link'
            link.symlink_to(private / 'absent')
            base = ['com.apple.calculator', '--helper', '--guide', '--steps']
            flag = '--outcome-receipt'
            good = str(private / 'new.json')
            cases = [
                base + [flag], base + [flag, 'relative'], base + [flag + '=' + good],
                base + [flag, good, flag, good], base + [flag, '--idle-timeout', '3', good],
                base + ['--idle-timeout', flag, good], base + ['--goal', flag, good],
                [base[0], '--helper', '--goal', '--guide', '--steps', flag, good, '--task', 'new'],
                [base[0], '--helper', '--guide', '--why', '--steps', flag, good, '--task', 'new'],
                [base[0], '--detail', '--helper', '--guide', '--steps', flag, good, '--task', 'new'],
                base[:3] + [flag, good], base + [flag, str(occupied)], base + [flag, str(link)],
                base + [flag, str(loose / 'new.json')], base + [flag, str(alias / 'new.json')],
                base + [flag, str(private) + '/../private/new.json'],
            ]
            for excluded in (['--window-id', '12'], ['--window-match', 'title=Calc'],
                             ['--save', good], ['--then', base[0]], ['--receipt', good],
                             ['--reuse-guide'], ['--document', good], ['--journal-dir', good]):
                cases.append(base + [flag, good, *excluded])
            for args in cases:
                with (self.subTest(args=args), patch.object(cli, '_make_driver') as make,
                      patch('haejo.task.start') as create_task,
                      patch('haejo.session.sandboxed', return_value=False),
                      patch('haejo.session.KeepAwake', side_effect=contextlib.nullcontext),
                      contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
                    self.assertEqual(2, cli.main(['session', *args]))
                    make.assert_not_called()
                    create_task.assert_not_called()
            self.assertEqual('keep', occupied.read_text())
            self.assertEqual({occupied, link}, set(private.iterdir()))

    def test_target_and_parameter_repairs_prepare_once_and_keep_template(self):
        from haejo.flow_session import read_session_flow,prepare_session_flow
        target='com.apple.calculator'
        doc={'name':'read','target':target,'params':{'id':None},'steps':[{
            'action':'read','selector':{'identifier':'{{id}}'},
            'safety':{'effects':['read'],'reversibility':'reversible'}}]}
        wrong={**doc,'target':'PRIVATE_TARGET'}
        corrected={**doc,'params':{'id':'StandardInputView'}}
        messages=[]
        with patch('haejo.flow_session.os.isatty',return_value=True), \
             patch('haejo.flow_session.read_flow_line',side_effect=[json.dumps(wrong),json.dumps(doc),json.dumps(corrected)]):
            flow,template=read_session_flow(42,5,messages.append,
                prepare=lambda parsed:prepare_session_flow(parsed,target))
        self.assertEqual('StandardInputView',flow.steps[0].selector.identifier)
        self.assertIn('{{id}}',template)
        self.assertIn('target:','\n'.join(messages));self.assertIn('params:','\n'.join(messages))
        self.assertNotIn('PRIVATE_TARGET','\n'.join(messages))

    def test_authoring_metrics_count_repairs_without_input_values(self):
        from haejo.flow_session import read_session_flow
        metrics={};good=json.dumps(calculator_example());bad='{"private":"PRIVATE_SENTINEL"}'
        with patch('haejo.flow_session.os.isatty',return_value=True), \
             patch('haejo.flow_session.read_flow_line',side_effect=['{',bad,good]):
            read_session_flow(42,5,lambda _:None,metrics=metrics)
        self.assertEqual(3,metrics['flow_input_attempts'])
        self.assertEqual(2,metrics['flow_input_corrections'])
        self.assertEqual(len(('{'+bad+good).encode()),metrics['flow_input_utf8_bytes'])
        self.assertNotIn('PRIVATE',str(metrics))

    def test_default_observation_preserves_task_data_and_hides_only_diagnostics(self):
        observe=Calculator.observe
        def measured(app,*args,**kwargs):
            data=observe(app,*args,**kwargs)
            data.update(observation_timing_ms={'read':5},observation_metrics={'nodes':8},
                        window_listing_diagnostic={'scope':'diagnostic'},coordination_elapsed_ms=2)
            return data
        for timed in (False,True):
            with self.subTest(timed=timed),patch.object(Calculator,'observe',measured):
                args=['com.apple.calculator','--helper']+(['--timings'] if timed else [])
                code,app,_,messages=self.run_with(calculator_example(),args=args)
                packet=json.loads(next(m for m in messages if m.startswith('{') and json.loads(m).get('type')=='observation'))
                self.assertEqual(0,code);self.assertEqual('408',app.value)
                self.assertIn('tree',packet);self.assertIn('obs_id',packet)
                self.assertEqual(timed,'observation_metrics' in packet)
                self.assertEqual(timed,'window_listing_diagnostic' in packet)

    def test_windows_corrections_share_one_input_reader(self):
        from haejo.flow_session import read_session_flow
        reader=Mock(side_effect=[b'{}\n',(json.dumps(calculator_example())+'\n').encode()])
        with patch('haejo.flow_session.sys.platform','win32'), \
             patch('haejo.flow_session.os.isatty',return_value=True), \
             patch('haejo.flow_session._windows_reader',return_value=reader) as factory:
            flow=read_session_flow(42,5,lambda message:None)
        self.assertEqual('com.apple.calculator',flow.target)
        factory.assert_called_once_with(42)
        self.assertEqual(2,reader.call_count)

    def test_interactive_schema_repair_reuses_observation_and_dispatches_once(self):
        app=Calculator();app.close=Mock();make=Mock(return_value=app)
        runner=Mock(return_value=0);messages=[]
        master,slave=pty.openpty();writers=[]
        def emit(message):
            messages.append(message)
            if message.startswith('HAEJO_SESSION_READY send'):
                os.write(master,b'{"private":"PRIVATE_SENTINEL"}\n')
            elif message.startswith('session_invalid_flow:'):
                self.assertEqual([],app.calls)
                runner.assert_not_called()
                payload=(json.dumps(calculator_example())+'\n').encode()
                def write_correction():
                    offset=0
                    while offset<len(payload):offset+=os.write(master,payload[offset:])
                writer=threading.Thread(target=write_correction,daemon=True)
                writers.append(writer);writer.start()
        try:
            with os.fdopen(os.dup(slave)) as stream:
                result=run_session(['com.apple.calculator','--helper','--guide'],make_driver=make,
                                   run_flow=runner,stdin=stream,emit=emit)
        finally:
            for writer in writers:writer.join(2)
            os.close(master);os.close(slave)
        self.assertEqual(0,result);make.assert_called_once();runner.assert_called_once()
        self.assertEqual(1,app.observations)
        self.assertEqual(1,sum(m.startswith('HAEJO_FLOW_GUIDE') for m in messages))
        self.assertEqual(2,sum(m.startswith('HAEJO_SESSION_READY') for m in messages))
        self.assertNotIn('PRIVATE_SENTINEL','\n'.join(messages))
        app.close.assert_called_once()

    def test_repair_keeps_original_deadline_and_eof_does_not_loop(self):
        from haejo.flow_session import read_session_flow
        with patch('haejo.flow_session.os.isatty',return_value=True), \
             patch('haejo.flow_session.time.monotonic',side_effect=[100,101,104]), \
             patch('haejo.flow_session.read_flow_line',side_effect=['{}',TimeoutError()]) as read:
            with self.assertRaises(TimeoutError):read_session_flow(3,5,lambda message:None)
            self.assertEqual([4,1],[call.args[1] for call in read.call_args_list])
        with patch('haejo.flow_session.read_flow_line',side_effect=ValueError('session_input_closed')) as read:
            with self.assertRaisesRegex(ValueError,'session_input_closed'):
                read_session_flow(3,5,lambda message:None)
            read.assert_called_once()

    def test_stored_comparisonless_skip_keeps_legacy_load_and_execution(self):
        from haejo.flow import Flow, replay
        doc=calculator_example()
        doc['steps'][0]['skip_if']={'field':{'identifier':'StandardInputView'}}
        flow=Flow.from_json(json.dumps(doc))
        self.assertFalse(flow.steps[0].skip_if.check('0 TextArea Value: 0'))
        app=Calculator()
        self.assertTrue(replay(app,flow).ok)
        self.assertEqual('408',app.value)
        result,app,make,messages=self.run_with(doc)
        self.assertEqual(2,result)
        self.assertEqual([],app.calls)

    def test_comparisonless_check_refuses_before_any_input(self):
        for check in ({'field':{'identifier':'StandardInputView'},'value':'PRIVATE'},
                      {'field':{'identifier':'StandardInputView'}},
                      {'all_of':[{'field':{'identifier':'StandardInputView'}}]}):
            with self.subTest(check=check):
                doc=calculator_example()
                doc['steps'][0]['postcondition']=check
                result,app,make,messages=self.run_with(doc)
                self.assertEqual(2,result)
                self.assertEqual([],app.calls)
                text='\n'.join(messages)
                self.assertIn('steps[0].postcondition',text)
                self.assertIn('equals',text)
                self.assertNotIn('PRIVATE',text)

    def run_with(self, doc, args=None, runner=None, saved_flows=None):
        import tempfile
        from haejo.cli import _run_flow
        app=Calculator();app.close=Mock()
        make=Mock(return_value=app);messages=[]
        # Saved-Flow discovery reads (user, bundled) folders; an empty one
        # keeps the checkout's own flows/ out of these sessions.
        empty=tempfile.TemporaryDirectory()
        user,bundled=saved_flows or (empty.name,empty.name)
        read,write=os.pipe()
        try:
            os.write(write,(json.dumps(doc,ensure_ascii=False)+'\n').encode());os.close(write);write=None
            with os.fdopen(read) as stream,contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()), \
                 patch('haejo.cli._make_driver',side_effect=AssertionError('second startup')), \
                 patch('haejo.cli._indicator_for',return_value=contextlib.nullcontext()), \
                 patch('haejo.store.default_directory',return_value=user), \
                 patch('haejo.store.builtin_directory',return_value=bundled):
                result=run_session(args or ['com.apple.calculator','--helper'],make_driver=make,
                                   run_flow=runner or _run_flow,stdin=stream,emit=messages.append)
        finally:
            if write is not None:os.close(write)
            empty.cleanup()
        return result,app,make,messages

    def test_one_driver_is_reused_and_replay_refreshes_observations(self):
        result,app,make,messages=self.run_with(calculator_example())
        self.assertEqual(0,result);self.assertEqual('408',app.value)
        self.assertEqual(1,make.call_count);app.close.assert_called_once()
        self.assertGreater(app.observations,1)
        self.assertTrue(any(line.startswith('HAEJO_SESSION_READY') for line in messages))

    def test_guide_is_opt_in_and_precedes_observation_without_extra_driver(self):
        for guide in (False, True):
            args=['com.apple.calculator','--helper'] + (['--guide'] if guide else [])
            result,app,make,messages=self.run_with(calculator_example(),args=args)
            self.assertEqual(0,result);self.assertEqual(1,make.call_count)
            self.assertEqual('408',app.value)
            self.assertEqual(guide, messages[0].startswith('HAEJO_FLOW_GUIDE'))
            if guide:
                self.assertEqual('observation', json.loads(messages[1])['type'])

    def test_session_timings_separate_flow_input_wait_from_replay(self):
        result,app,make,messages=self.run_with(calculator_example(),args=[
            'com.apple.calculator','--helper','--guide','--timings'])
        self.assertEqual(0,result)
        timing=json.loads(messages[-1].removeprefix('HAEJO_SESSION_TIMINGS '))
        keys=('observation_ready_seconds','input_ready_seconds','flow_received_seconds',
              'replay_done_seconds','session_done_seconds')
        self.assertEqual(list(keys),list(sorted(keys,key=lambda k:timing[k])))
        self.assertEqual(set(keys)|{"flow_input_attempts","flow_input_utf8_bytes"},set(timing))
        self.assertEqual(1,timing["flow_input_attempts"])
        self.assertGreater(timing["flow_input_utf8_bytes"],0)

    def test_target_mismatch_and_malformed_json_are_before_input(self):
        for doc in ({**calculator_example(),'target':'another.app'}, {'private':'PERSONAL_TEXT'}):
            result,app,make,messages=self.run_with(doc)
            self.assertEqual(2,result);self.assertEqual([],app.calls);app.close.assert_called_once()
            self.assertNotIn('PERSONAL_TEXT','\n'.join(messages))

    def test_same_callback_cannot_be_used_as_interactive_approval(self):
        runner=Mock(return_value=1)
        result,app,make,messages=self.run_with(calculator_example(),runner=runner)
        self.assertIs(app,runner.call_args.kwargs['_driver'])
        self.assertFalse(runner.call_args.kwargs['_confirm']('approve'))
        self.assertEqual(1,result);app.close.assert_called_once()

    def test_failed_flow_is_not_replayed(self):
        runner=Mock(return_value=1)
        result,app,make,messages=self.run_with(calculator_example(),runner=runner)
        self.assertEqual(1,result);self.assertEqual(1,runner.call_count)

    def test_invalid_flags_never_start_a_driver(self):
        for args in (['com.apple.calculator'],['--helper','--helper','com.apple.calculator'],
                     ['com.apple.calculator','--helper','--yes'],
                     ['com.apple.calculator','--helper','--document','/path'],
                     ['com.apple.calculator','--helper','--idle-timeout','0']):
            with self.subTest(args=args):
                result,app,make,messages=self.run_with(calculator_example(),args=args)
                self.assertEqual(2,result);make.assert_not_called();app.close.assert_not_called()

    def test_model_judgment_is_refused_before_input(self):
        doc=calculator_example();doc['steps']=[{'action':'decide','params':{
            'question':'Which?','choices':['yes','no'],'into':'choice'}}]
        result,app,make,messages=self.run_with(doc)
        self.assertEqual(2,result);self.assertEqual([],app.calls);app.close.assert_called_once()

    def test_extra_flow_and_over_budget_input_are_rejected(self):
        for data in (b'{}\n{}\n',b'x'*101):
            read,write=os.pipe()
            try:
                os.write(write,data)
                with patch('haejo.flow_session.MAX_FLOW_BYTES',100),self.assertRaises(ValueError):
                    read_flow_line(read,1)
            finally:os.close(read);os.close(write)

    def test_idle_timeout_and_eof_are_terminal(self):
        read,write=os.pipe()
        try:
            with self.assertRaises(TimeoutError):read_flow_line(read,.01)
            os.close(write);write=None
            with self.assertRaisesRegex(ValueError,'session_input_closed'):read_flow_line(read,1)
        finally:
            os.close(read)
            if write is not None:os.close(write)

    def test_tty_flags_restored_and_long_json_not_echoed(self):
        import termios
        master,slave=pty.openpty();before=termios.tcgetattr(slave)
        try:
            with self.assertRaisesRegex(RuntimeError,'stop'):
                with flow_input_mode(slave):
                    current=termios.tcgetattr(slave)
                    self.assertFalse(current[3]&termios.ICANON)
                    self.assertFalse(current[3]&termios.ECHO)
                    payload=b'"'+b'x'*5000+b'"\n'
                    def write_payload():
                        offset=0
                        while offset<len(payload):offset+=os.write(master,payload[offset:])
                    writer=threading.Thread(target=write_payload,daemon=True)
                    writer.start()
                    self.assertEqual(payload[:-1].decode(),read_flow_line(slave,1))
                    writer.join(1)
                    self.assertFalse(writer.is_alive())
                    raise RuntimeError('stop')
            after=termios.tcgetattr(slave)
            # Darwin may set its kernel-managed PENDIN flag when canonical
            # mode is restored. All configured flags and control chars match.
            before[3]&=~getattr(termios,'PENDIN',0)
            after[3]&=~getattr(termios,'PENDIN',0)
            self.assertEqual(before,after)
        finally:os.close(master);os.close(slave)


class SavedFlowDiscoveryTests(unittest.TestCase):
    """An app-wide `--guide` session names saved Flows for exactly that app."""

    TARGET = 'com.apple.calculator'

    def setUp(self):
        import tempfile
        self.root = tempfile.mkdtemp()
        self.user = os.path.join(self.root, 'user')
        self.bundled = os.path.join(self.root, 'bundled')
        os.makedirs(self.user); os.makedirs(self.bundled)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root)

    def write(self, folder, name, mutate=None):
        doc = calculator_example(); doc['name'] = name
        doc['params'] = {'PRIVATE_PARAM': 'PRIVATE_VALUE'}
        doc['intents'] = ['PRIVATE_INTENT']
        if mutate:
            mutate(doc)
        with open(os.path.join(folder, name + '.json'), 'w') as f:
            json.dump(doc, f)

    def discover(self, **kw):
        from haejo.flow_library import discover_for_target
        with patch('haejo.flow_library._builtin_names', return_value={'a_builtin_recipe'}):
            return discover_for_target(kw.pop('target', self.TARGET), user_dir=self.user,
                                       builtin_dir=self.bundled, **kw)

    def test_only_exact_safe_flows_are_named_with_counts_and_digest(self):
        for name in ('d_flow', 'a_flow', 'c_flow', 'b_flow'):
            self.write(self.user, name)
        self.write(self.user, 'a_other_app', lambda d: d.update(target='com.apple.Calculator'))
        self.write(self.user, 'a_window', lambda d: d.update(window={'title': 'Calculator'}))
        self.write(self.user, 'a_decide', lambda d: d['steps'].insert(0, {
            'action': 'decide', 'params': {'into': 'choice', 'question': 'Which?', 'choices': ['a', 'b']}}))
        self.write(self.user, 'a_visual', lambda d: d['steps'].insert(0, {
            'action': 'visual', 'params': {'scope': 'window'}, 'safety': {'effects': ['read']}}))
        self.write(self.user, 'a_credential', lambda d: d['steps'][2].update(
            safety={'effects': ['write_ephemeral'], 'data_classes': ['credential']}))
        self.write(self.user, 'a_shadowed'); self.write(self.bundled, 'a_shadowed')
        self.write(self.user, 'a_builtin_recipe')
        with open(os.path.join(self.user, 'a_corrupt.json'), 'w') as f:
            f.write('{"schema":')
        with open(os.path.join(self.user, 'a_legacy.json'), 'w') as f:
            json.dump({'schema': 1, 'name': 'a_legacy', 'target': self.TARGET, 'steps': []}, f)
        os.symlink(os.path.join(self.user, 'b_flow.json'), os.path.join(self.user, 'a_link.json'))
        os.mkfifo(os.path.join(self.user, 'a_fifo.json'))
        # A valid matching Flow, only too large to read here.
        large = calculator_example(); large['name'] = 'a_large'
        with open(os.path.join(self.user, 'a_large.json'), 'w') as f:
            f.write(json.dumps(large) + ' ' * (1024 * 1024))
        found = self.discover()
        self.assertEqual(['a_flow', 'b_flow', 'c_flow'], [entry['name'] for entry in found['flows']])
        self.assertEqual((self.TARGET, 'exact_target', True), (found['target'], found['match'], found['more']))
        self.assertEqual({'name', 'source', 'steps', 'params', 'consequential_steps', 'content_sha256'},
                         set(found['flows'][0]))
        self.assertEqual(('user', 1), (found['flows'][0]['source'], found['flows'][0]['params']))
        text = json.dumps(found)
        for private in ('PRIVATE', self.root, 'AllClear'):
            self.assertNotIn(private, text)

    def test_a_saved_flow_with_a_bom_is_named_with_the_digest_of_its_bytes(self):
        import hashlib
        self.write(self.user, 'a_bom')
        path = Path(self.user, 'a_bom.json')
        path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
        found = self.discover()
        self.assertEqual([('a_bom', hashlib.sha256(path.read_bytes()).hexdigest())],
                         [(e['name'], e['content_sha256']) for e in found['flows']])

    def test_bundled_flows_count_and_nothing_matches_loosely_or_is_created(self):
        self.write(self.bundled, 'kept')
        self.assertEqual([('kept', 'bundled')],
                         [(e['name'], e['source']) for e in self.discover()['flows']])
        for target in ('com.apple.Calculator', 'Calculator', 'com.apple', '{{app}}', 'com.apple.calculator '):
            self.assertIsNone(self.discover(target=target))
        missing = os.path.join(self.root, 'absent')
        from haejo.flow_library import discover_for_target
        self.assertIsNone(discover_for_target(self.TARGET, user_dir=missing, builtin_dir=missing))
        self.assertFalse(os.path.exists(missing))

    def test_a_folder_beyond_the_scan_bound_is_skipped_whole(self):
        self.write(self.user, 'z_flow')
        with patch('haejo.flow_library._DISCOVERY_NAMES', 1):
            self.write(self.user, 'y_flow')
            self.assertIsNone(self.discover())

    def test_bundled_match_is_hidden_by_a_user_symlink_or_unscanned_file(self):
        self.write(self.bundled, 'shared_flow')
        self.write(self.user, 'different_flow', lambda flow: flow.update(target='com.apple.TextEdit'))
        link = os.path.join(self.user, 'shared_flow.json')
        os.symlink(os.path.join(self.user, 'different_flow.json'), link)
        self.assertIsNone(self.discover())
        os.unlink(link)
        self.write(self.user, 'shared_flow', lambda flow: flow.update(target='com.apple.TextEdit'))
        with patch('haejo.flow_library._DISCOVERY_NAMES', 1):
            self.assertIsNone(self.discover())

    def run_session_args(self, args, doc=None):
        helper = FlowSessionTests('test_one_driver_is_reused_and_replay_refreshes_observations')
        return helper.run_with(calculator_example() if doc is None else doc, args=args,
                               saved_flows=(self.user, self.bundled))

    def test_marker_follows_an_app_wide_guide_only_and_keeps_the_session(self):
        self.write(self.user, 'saved_calc')
        for steps in (False, True):
            with self.subTest(steps=steps):
                args = [self.TARGET, '--helper', '--guide'] + (['--steps'] if steps else [])
                full = calculator_example()
                doc = {'steps': full['steps']} if steps else full
                result, app, make, messages = self.run_session_args(args, doc)
                self.assertEqual((0, '408', 1), (result, app.value, make.call_count))
                self.assertTrue(messages[0].startswith('HAEJO_FLOW_GUIDE'))
                self.assertEqual('observation', json.loads(messages[1])['type'])
                markers = [i for i, line in enumerate(messages) if line.startswith('HAEJO_SAVED_FLOWS ')]
                self.assertEqual([2], markers)
                self.assertTrue(messages[3].startswith('HAEJO_SESSION_READY'))
                found = json.loads(messages[2].removeprefix('HAEJO_SAVED_FLOWS '))
                candidate, = found['flows']
                self.assertEqual('saved_calc', candidate['name'])
                self.assertRegex(candidate['content_sha256'], r'^[0-9a-f]{64}$')
                for private in ('PRIVATE', self.root, 'AllClear'):
                    self.assertNotIn(private, messages[2])
                for instruction in ('flows show <name> --json', 'exact target match', 'same content_sha256',
                                    'absolute file path', 'flow.schema and flow.params', 'literal -p name=value',
                                    'every changed input', 'saved defaults only when clearly intended',
                                    'one shell argument', 'flow.literal_params', 'credential flow for secrets',
                                    'out of command arguments',
                                    '--flow-sha256', '--strict-params', '--helper --think 0',
                                    'HAEJO_TASK_CONTINUE', 'compact steps'):
                    self.assertIn(instruction, found['guidance'])

    def test_saved_flow_discovery_is_skipped_for_excluded_scopes(self):
        self.write(self.user, 'saved_calc')
        guide = [self.TARGET, '--helper', '--guide', '--steps']
        document = os.path.join(self.root, 'document.txt')
        for args in ([self.TARGET, '--helper'], guide + ['--reuse-guide'],
                     guide + ['--then', self.TARGET], guide + ['--window-id', '99'],
                     guide + ['--save', os.path.join(self.root, 'new.json')],
                     ['com.apple.TextEdit', *guide[1:], '--document', document]):
            with (self.subTest(args=args),
                  patch('haejo.window_scope.bind_window', return_value=None),
                  patch('haejo.document_scope.DocumentScopedDriver', side_effect=lambda driver, *_: driver),
                  patch('haejo.flow_library.discover_for_target') as discover):
                _, _, _, messages = self.run_session_args(args)
                self.assertTrue(any(line.startswith('HAEJO_SESSION_READY') for line in messages))
                discover.assert_not_called()
                self.assertFalse(any(line.startswith('HAEJO_SAVED_FLOWS') for line in messages))

    def test_compact_guide_without_matches_still_accepts_steps(self):
        result, app, make, messages = self.run_session_args([self.TARGET, '--helper', '--guide', '--steps'],
                                                           {'steps': calculator_example()['steps']})
        self.assertEqual((0, '408', 1), (result, app.value, make.call_count))
        self.assertTrue(messages[2].startswith('HAEJO_SESSION_READY'))
        self.assertFalse(any(line.startswith('HAEJO_SAVED_FLOWS') for line in messages))

    def test_discovery_digest_rejects_changes_before_or_after_detail(self):
        from pathlib import Path
        from haejo import cli, flow_library
        from haejo.store import FlowStore

        path = Path(self.user) / 'saved_calc.json'
        store = FlowStore(self.user, builtin_path=self.bundled)
        original = dict(calculator_example(), name='saved_calc')
        replaced = dict(original, target='com.example.OwnedFixture')
        for when in ('before', 'after'):
            with self.subTest(when=when):
                path.write_text(json.dumps(original), encoding='utf-8')
                hint, = self.discover()['flows']
                if when == 'before':
                    path.write_text(json.dumps(replaced), encoding='utf-8')
                with patch.object(flow_library, '_readiness', return_value={}):
                    shown = flow_library.detail('saved_calc', store)['flow']
                self.assertEqual(when == 'after', shown['content_sha256'] == hint['content_sha256'])
                self.assertEqual(when == 'after', shown['target'] == self.TARGET)
                if when == 'after':
                    path.write_text(json.dumps(replaced), encoding='utf-8')
                with (patch.object(cli, '_make_driver') as make,
                      contextlib.redirect_stderr(io.StringIO()) as stderr):
                    self.assertEqual(2, cli._dispatch_command('run', [shown['path'], '--flow-sha256',
                                                                    hint['content_sha256'], '--strict-params',
                                                                    '--helper', '--think', '0']))
                make.assert_not_called()
                self.assertIn('flow_changed', stderr.getvalue())

    def test_discovery_failure_leaves_the_session_unchanged(self):
        with patch('haejo.flow_library.discover_for_target', side_effect=RuntimeError('boom')):
            result, app, _, messages = self.run_session_args([self.TARGET, '--helper', '--guide'])
        self.assertEqual((0, '408'), (result, app.value))
        self.assertFalse(any(line.startswith('HAEJO_SAVED_FLOWS') for line in messages))

    def test_saved_flow_handoff_closes_without_dispatch_or_false_failure(self):
        self.write(self.user, 'saved_calc')
        helper = FlowSessionTests('test_one_driver_is_reused_and_replay_refreshes_observations')
        for guide in (True, False):
            with self.subTest(guide=guide):
                runner = Mock()
                args = [self.TARGET, '--helper', '--steps'] + (['--guide'] if guide else [])
                code, app, _, messages = helper.run_with({'end_for_saved_flow': True}, args=args,
                                                        runner=runner, saved_flows=(self.user, self.bundled))
                runner.assert_not_called()
                app.close.assert_called_once()
                self.assertEqual(0 if guide else 2, code)
                self.assertEqual(guide, 'HAEJO_SESSION_CLOSED saved_flow_handoff' in messages)
                self.assertEqual(not guide, any(line.startswith('session_invalid_flow:') for line in messages))
