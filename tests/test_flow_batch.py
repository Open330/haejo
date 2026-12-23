try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import Mock, patch

from haejo.command_help import calculator_example
from haejo.flow_batch import run_batch, RequestLines, BatchDriver
from haejo.menu_approval import PENDING_EXIT
from tests.test_flow_safety_defaults import Calculator

# The signed helper is macOS-only; Windows batches run without --helper.
HELPER = [] if sys.platform == 'win32' else ['--helper']


def batch_rows(messages):
    marker = 'HAEJO_BATCH_RESULT '
    return [json.loads(line.removeprefix(marker)) for line in messages if line.startswith(marker)]


class SignedCalculator(Calculator):
    def observe(self, *args, **kwargs):
        return super().observe(*args)


class BatchTests(unittest.TestCase):
    def execute(self, records, *, args=None, doc=None, runner=None, fail_reconnect=False):
        from haejo.cli import _run_flow
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'flow.json';src.write_text(json.dumps(doc or calculator_example()))
            app=SignedCalculator();app.close=Mock();make=Mock(return_value=app);messages=[]
            if fail_reconnect:
                make.side_effect = [app, OSError('PRIVATE_CONNECTION_FAILURE')]
            read,write=os.pipe()
            try:
                os.write(write,records.encode());os.close(write);write=None
                with os.fdopen(read) as stream,contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()), \
                     patch('haejo.cli._indicator_for',return_value=contextlib.nullcontext()), \
                     patch('haejo.cli._make_driver',side_effect=AssertionError('extra connection')):
                    result=run_batch([str(src),*HELPER]+(args or []),make_driver=make,
                                     run_flow=runner or _run_flow,stdin=stream,emit=messages.append)
            finally:
                if write is not None:os.close(write)
        return result,app,make,messages

    def test_multiple_jobs_reuse_driver_but_observe_and_verify_each_time(self):
        code,app,make,messages=self.execute('{"params":{}}\n'*3,args=['--max-jobs','3'])
        self.assertEqual(0,code);self.assertEqual(1,make.call_count);app.close.assert_called_once()
        results=[json.loads(s[len('HAEJO_BATCH_RESULT '):]) for s in messages if s.startswith('HAEJO_BATCH_RESULT ')]
        self.assertEqual([1,2,3],[r['job'] for r in results]);self.assertEqual('408',app.value)
        self.assertTrue(all(set(row) == {'job', 'exit', 'seconds', 'model_requests', 'failed_step',
                                        'remaining_steps', 'next'} for row in results))
        self.assertGreater(app.observations,3)
        self.assertNotIn('tree','\n'.join(messages))
        self.assertEqual(0,json.loads(messages[-1][len('HAEJO_BATCH_DONE '):])['completed']-3)
    def test_the_helper_flag_follows_the_platform(self):
        # Required on macOS, refused on Windows, before any connection.
        make=Mock();messages=[]
        for platform,args,code in (('darwin',[],2),('win32',['--helper'],2)):
            with patch('haejo.flow_batch.sys.platform',platform):
                self.assertEqual(code,run_batch(['calc_example',*args],make_driver=make,run_flow=Mock(),
                                                stdin=io.StringIO(),emit=messages.append,load_recipe=Mock()))
        make.assert_not_called()

    def test_ios_file_and_saved_batches_refuse_before_driver_or_input(self):
        from haejo.flow import Flow
        doc=calculator_example()
        doc['target']='ios://00000000-0000000000000000/com.example.OwnedCounter'
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'ios.json';source.write_text(json.dumps(doc))
            for platform,helper in (('darwin',['--helper']),('win32',[])):
                for saved in (False,True):
                    with self.subTest(platform=platform,saved=saved):
                        make=Mock(side_effect=AssertionError('must not connect'))
                        runner=Mock(side_effect=AssertionError('must not dispatch'))
                        stdin=Mock();stdin.fileno.side_effect=AssertionError('must not read requests')
                        messages=[];loader=Mock(return_value=Flow.from_json(json.dumps(doc)))
                        with patch('haejo.flow_batch.sys.platform',platform):
                            code=run_batch(['owned_ios' if saved else str(source),*helper],
                                make_driver=make,run_flow=runner,stdin=stdin,
                                emit=messages.append,load_recipe=loader)
                        self.assertEqual(2,code)
                        self.assertEqual([{'type':'error','error':'ios_bridge_not_configured',
                                           'effect':'not_started'}],[json.loads(m) for m in messages])
                        make.assert_not_called();runner.assert_not_called();stdin.fileno.assert_not_called()

    def test_windows_reads_requests_without_select(self):
        read,write=os.pipe()
        os.write(write,b'{"params":{}}\n');os.close(write)
        with patch('haejo.flow_batch.select.select',side_effect=OSError('sockets only')):
            reader=RequestLines(read,platform='win32')
            self.assertEqual('{"params":{}}',reader.read(2));self.assertIsNone(reader.read(2))
        os.close(read)

    def test_a_saved_name_repeats_the_recipe_replay_would_run(self):
        from haejo.cli import _run_flow
        from haejo.flow import Flow
        loaded=[]
        def load(name):
            loaded.append(name);return Flow.from_json(json.dumps(calculator_example()))
        app=SignedCalculator();app.close=Mock();make=Mock(return_value=app);messages=[]
        read,write=os.pipe();os.write(write,b'{"params":{}}\n'*2);os.close(write)
        with os.fdopen(read) as stream,contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()), \
             patch('haejo.cli._indicator_for',return_value=contextlib.nullcontext()):
            code=run_batch(['calc_example',*HELPER,'--max-jobs','2'],make_driver=make,run_flow=_run_flow,
                           stdin=stream,emit=messages.append,load_recipe=load)
        self.assertEqual((0,['calc_example'],1),(code,loaded,make.call_count))
        self.assertEqual(2,sum(m.startswith('HAEJO_BATCH_RESULT ') for m in messages))
        # A path (or a .json name) is still read as a file, never as a recipe name.
        for path in ('/missing/flow.json','flow.json'):
            messages.clear()
            self.assertEqual(2,run_batch([path,*HELPER],make_driver=make,run_flow=_run_flow,
                                         stdin=io.StringIO(),emit=messages.append,load_recipe=load))
            self.assertTrue(messages[0].startswith('invalid_flow'));self.assertEqual(['calc_example'],loaded)
        # An unknown name is refused before any connection.
        missing=Mock(side_effect=FileNotFoundError('no such recipe'))
        self.assertEqual(2,run_batch(['nope',*HELPER],make_driver=make,run_flow=_run_flow,
                                     stdin=io.StringIO(),emit=messages.append,load_recipe=missing))
        self.assertEqual(1,make.call_count)

    def test_parameter_jobs_bind_independently_without_mutating_defaults(self):
        doc=calculator_example();doc['params']={'expected':'408'}
        doc['steps'][-1]['postcondition']['equals']='{{expected}}'
        seen=[]
        def runner(flow,*args,**kwargs):seen.append(flow.steps[-1].postcondition.equals);return 0
        code,app,make,msg=self.execute('{"params":{"expected":"1"}}\n{"params":{}}\n',doc=doc,runner=runner)
        self.assertEqual(0,code);self.assertEqual(['1','408'],seen)
    def test_failure_and_unknown_completion_never_execute_next_buffered_job(self):
        for runner in (Mock(return_value=1),Mock(side_effect=TimeoutError('PRIVATE_TEXT'))):
            code,app,make,msg=self.execute('{"params":{}}\n'*3,runner=runner)
            self.assertEqual(1,code);self.assertEqual(1,runner.call_count);app.close.assert_called_once()
            self.assertNotIn('PRIVATE_TEXT','\n'.join(msg))

    def test_pending_menu_approval_reports_the_first_row_and_stops(self):
        with (patch('haejo.menu_approval.enabled', return_value=True),
              patch('haejo.flow_batch.menu_enabled', return_value=True),
              patch('haejo.menu_approval.plan', return_value=({}, [], {'type': 'approval_pending',
                                                                    'id': 'PRIVATE_APPROVAL'})) as plan,
              patch.object(RequestLines, 'read', autospec=True, side_effect=RequestLines.read) as read):
            code, app, _, messages = self.execute('{"params":{}}\n' * 2)
        self.assertEqual(PENDING_EXIT, code)
        self.assertEqual((1, 1, []), (plan.call_count, read.call_count, app.calls))
        app.close.assert_called_once()
        row, = batch_rows(messages)
        self.assertEqual((1, PENDING_EXIT), (row['job'], row['exit']))
        self.assertEqual({'action': 'review_approval', 'automatic_resume': False}, row['next'])
        self.assertNotIn('run_outcome', row)
        self.assertEqual(0, json.loads(messages[-1].removeprefix('HAEJO_BATCH_DONE '))['completed'])
        self.assertNotIn('PRIVATE_APPROVAL', '\n'.join(messages))

    def test_row_outcomes_distinguish_verified_and_unchecked_success(self):
        for unchecked in (False, True):
            with self.subTest(unchecked=unchecked):
                doc = calculator_example()
                if unchecked:
                    doc['steps'].append({'click': 'One', 'unverified_ok': True})
                code, app, _, messages = self.execute('{"params":{"extra":"PRIVATE_ROW"}}\n',
                                                     args=['--row-outcomes'], doc=doc)
                row, = batch_rows(messages)
                self.assertEqual((0, 0, '4081' if unchecked else '408'), (code, row['exit'], app.value))
                expected = ({'outcome': 'completed_unchecked', 'effect': 'dispatched',
                             'reason': 'verification_missing'} if unchecked else
                            {'outcome': 'verified', 'effect': 'verified', 'reason': 'verification_observed'})
                self.assertEqual(expected, row['run_outcome'])
                self.assertNotIn('PRIVATE_ROW', '\n'.join(messages))

    def test_typed_approval_preflight_stops_after_prior_completed_row(self):
        for gate, expected_exit, outcome in (('approval_pending', PENDING_EXIT, 'approval_pending'),
                                             ('approval_denied', 1, 'approval_refused')):
            with (
                self.subTest(gate=gate),
                patch('haejo.menu_approval.enabled', return_value=True),
                patch('haejo.flow_batch.menu_enabled', return_value=True),
                patch('haejo.menu_approval.plan', side_effect=[({}, [], None), ({}, [], {'type': gate})]) as plan,
                patch.object(RequestLines, 'read', autospec=True, side_effect=RequestLines.read) as read,
            ):
                code, app, _, messages = self.execute('{"params":{}}\n' * 3, args=['--row-outcomes'])
                first, stopped = batch_rows(messages)
                self.assertEqual((expected_exit, 2, 2, '408'), (code, read.call_count, plan.call_count, app.value))
                self.assertEqual((1, 0, 'verified'), (first['job'], first['exit'], first['run_outcome']['outcome']))
                self.assertEqual((2, expected_exit), (stopped['job'], stopped['exit']))
                self.assertEqual({'outcome': outcome, 'effect': 'not_started', 'reason': outcome},
                                 stopped['run_outcome'])
                self.assertEqual(1, json.loads(messages[-1].removeprefix('HAEJO_BATCH_DONE '))['completed'])

    def test_typed_stop_reports_prior_dispatch_at_runtime_gate_or_unknown_completion(self):
        from haejo.flow import ReplayResult
        for gated in (False, True):
            with self.subTest(gated=gated):
                result = ReplayResult()
                result.events.append({'state': 'dispatched', 'effects': ['write_persistent']})
                if gated:
                    result.record(status='gated', step=2, gate='approval_pending', action_effect='not_started')
                else:
                    result.record(status='unverified', step=2, error='PRIVATE_REASON')
                with patch('haejo.flow.replay', return_value=result) as replay:
                    code, _, _, messages = self.execute('{"params":{}}\n' * 2, args=['--row-outcomes'])
                replay.assert_called_once()
                row, = batch_rows(messages)
                self.assertEqual((1, 1, 1), (code, row['job'], row['exit']))
                outcome, reason = (('approval_pending', 'approval_pending') if gated else
                                   ('dispatched_unknown', 'dispatch_uncertain'))
                self.assertEqual({'outcome': outcome, 'effect': 'dispatched', 'reason': reason, 'step_index': 2},
                                 row['run_outcome'])
                self.assertFalse(row['next']['automatic_resume'])
                self.assertNotIn('PRIVATE_REASON', '\n'.join(messages))

    def test_typed_uncertainty_overrides_zero_exit_and_stops_buffered_rows(self):
        for dispatched in (False, True):
            with self.subTest(dispatched=dispatched):
                states = []

                def runner(flow, flags, *, _run_state, **kwargs):
                    states.append(_run_state)
                    if len(states) == 1:
                        _run_state.set('verified', 'verified', 'verification_observed')
                    elif dispatched:
                        _run_state.set('dispatched_unknown', 'dispatched', 'dispatch_uncertain', 2)
                    print('{"type":"approval_pending"}')
                    return 0

                with patch.object(RequestLines, 'read', autospec=True, side_effect=RequestLines.read) as read:
                    code, _, _, messages = self.execute('{"params":{}}\n' * 3, args=['--row-outcomes'], runner=runner)
                first, stopped = batch_rows(messages)
                self.assertEqual((1, 2, 2), (code, len(states), read.call_count))
                self.assertIsNot(*states)
                self.assertEqual((1, 0, 'verified'), (first['job'], first['exit'], first['run_outcome']['outcome']))
                self.assertEqual((2, 1, None, None), (stopped['job'], stopped['exit'], stopped['failed_step'],
                                                      stopped['remaining_steps']))
                expected = ({'outcome': 'dispatched_unknown', 'effect': 'dispatched', 'reason': 'dispatch_uncertain',
                             'step_index': 2} if dispatched else
                            {'outcome': 'unknown', 'effect': 'unknown', 'reason': 'evidence_missing'})
                self.assertEqual(expected, stopped['run_outcome'])
                self.assertEqual({'action': 'inspect_receiving_state', 'automatic_resume': False}, stopped['next'])
                self.assertTrue(messages[-3].startswith('HAEJO_BATCH_RESULT '))
                self.assertTrue(messages[-2].startswith('HAEJO_BATCH_STOP uncertain_completion'))
                self.assertEqual(1, json.loads(messages[-1].removeprefix('HAEJO_BATCH_DONE '))['completed'])

    def test_typed_unchecked_success_continues_and_unknown_keeps_nonzero_exit(self):
        def unchecked(flow, flags, *, _run_state, **kwargs):
            _run_state.set('completed_unchecked', 'dispatched', 'verification_missing')
            return 0

        code, _, _, messages = self.execute('{"params":{}}\n' * 2, args=['--row-outcomes'], runner=unchecked)
        self.assertEqual(0, code)
        self.assertEqual([1, 2], [row['job'] for row in batch_rows(messages)])
        self.assertEqual(2, json.loads(messages[-1].removeprefix('HAEJO_BATCH_DONE '))['completed'])

        runner = Mock(return_value=3)
        code, _, _, messages = self.execute('{"params":{}}\n' * 2, args=['--row-outcomes'], runner=runner)
        row, = batch_rows(messages)
        self.assertEqual((3, 3, 'unknown'), (code, row['exit'], row['run_outcome']['outcome']))
        runner.assert_called_once()

    def test_typed_rows_reject_bad_parameters_but_do_not_invent_incomplete_rows(self):
        runner = Mock()
        for request, found_row in (('{"params":{"value":null}}\n', True), ('{"params":{}}', False), ('', False)):
            with self.subTest(request=request):
                code, _, _, messages = self.execute(request, args=['--row-outcomes'], runner=runner)
                self.assertEqual(2, code)
                rows = batch_rows(messages)
                if found_row:
                    row, = rows
                    self.assertEqual((1, 2), (row['job'], row['exit']))
                    self.assertEqual({'outcome': 'not_started', 'effect': 'not_started',
                                      'reason': 'invalid_parameters'}, row['run_outcome'])
                else:
                    self.assertEqual([], rows)
        runner.assert_not_called()

    def test_row_outcomes_reject_repair_and_invalid_flag_uses_before_connection(self):
        for options in (['--row-outcomes', '--auto-repair', 'codex'], ['--row-outcomes'] * 2,
                        ['--row-outcomes=true'], ['--max-jobs', '--row-outcomes', '1']):
            with self.subTest(options=options):
                code, _, make, messages = self.execute('{"params":{}}\n', args=options)
                self.assertEqual(2, code)
                make.assert_not_called()
                self.assertEqual([], batch_rows(messages))

    def test_typed_row_reports_window_reconnect_failure_before_dispatch(self):
        doc = calculator_example()
        doc['window'] = {'title': 'Calculator'}

        def verified(flow, flags, *, _run_state, **kwargs):
            _run_state.set('verified', 'verified', 'verification_observed')
            return 0

        runner = Mock(side_effect=verified)
        code, app, make, messages = self.execute('{"params":{}}\n' * 3, args=['--row-outcomes'],
                                                 doc=doc, runner=runner, fail_reconnect=True)
        runner.assert_called_once()
        app.close.assert_called_once()
        self.assertEqual((1, 2), (code, make.call_count))
        first, stopped = batch_rows(messages)
        self.assertEqual((1, 0, 2, 1), (first['job'], first['exit'], stopped['job'], stopped['exit']))
        self.assertEqual({'outcome': 'not_started', 'effect': 'not_started', 'reason': 'preflight_failed'},
                         stopped['run_outcome'])
        self.assertNotIn('PRIVATE_CONNECTION_FAILURE', '\n'.join(messages))

    def test_invalid_shape_or_incomplete_record_never_dispatches(self):
        for line in ('{"params":{"value":null}}\n','{"params":{},"flow":{}}\n','{"params":{}}','PRIVATE_TEXT\n'):
            runner=Mock(return_value=0)
            code,app,make,msg=self.execute(line,runner=runner)
            self.assertEqual(2,code);runner.assert_not_called();self.assertNotIn('PRIVATE_TEXT','\n'.join(msg))
    def test_job_limit_does_not_execute_queued_extra_records(self):
        runner=Mock(return_value=0)
        code,app,make,msg=self.execute('{"params":{}}\n'*4,args=['--max-jobs','2'],runner=runner)
        self.assertEqual(0,code);self.assertEqual(2,runner.call_count)
    def test_interruption_reports_failed_step_without_resume_authority(self):
        from haejo.flow import ReplayResult
        def runner(flow,flags,**kwargs):
            result=ReplayResult();result.record(status='error',step=2,error='postcondition_timeout')
            kwargs['_result_observer'](result)
            return 1
        code,app,make,messages=self.execute('{"params":{}}\n'*2,runner=runner)
        report=json.loads(next(m.removeprefix('HAEJO_BATCH_RESULT ') for m in messages if m.startswith('HAEJO_BATCH_RESULT ')))
        self.assertEqual(1,code);self.assertEqual(2,report['failed_step'])
        self.assertGreater(report['remaining_steps'],0);self.assertFalse(report['next']['automatic_resume'])
    def test_repair_suffix_failure_maps_back_to_original_flow(self):
        from haejo.flow import ReplayResult
        def repair(self,recipe,params,flags,*,driver,run_flow,emit):
            segment=recipe.bind();segment.steps=segment.steps[2:]
            return run_flow(segment,flags,_driver=driver,_confirm=lambda _:False),recipe
        def runner(segment,flags,**kwargs):
            result=ReplayResult();result.record(status='error',step=1,error='target_missing')
            kwargs['_result_observer'](result);return 1
        with patch('haejo.auto_repair.AutoRepair.run',new=repair):
            code,app,make,messages=self.execute('{"params":{}}\n',args=['--auto-repair','codex'],runner=runner)
        report=json.loads(next(m.removeprefix('HAEJO_BATCH_RESULT ') for m in messages if m.startswith('HAEJO_BATCH_RESULT ')))
        self.assertEqual(1,code);self.assertEqual(3,report['failed_step'])
    def test_invalid_limits_and_target_or_model_changes_refuse_before_connection(self):
        for args in (['--max-jobs','0'],['--max-jobs','1001'],['--idle-timeout','0'],['--document','/tmp/doc']):
            code,app,make,msg=self.execute('',args=args)
            self.assertEqual(2,code);make.assert_not_called()
        doc=calculator_example();doc['target']='{{app}}'
        code,app,make,msg=self.execute('',doc=doc);self.assertEqual(2,code);make.assert_not_called()
        doc=calculator_example();doc['steps']=[{'action':'decide','params':{'into':'choice','question':'Which?','choices':['a','b']}}]
        code,app,make,msg=self.execute('',doc=doc);self.assertEqual(2,code);make.assert_not_called()
    def test_yes_carries_the_users_approval_to_every_job(self):
        seen=[]
        def runner(flow,args,_driver,_confirm,_result_observer=None,**_):
            seen.append((_confirm('send the form'),'--yes' in args));return 0
        code,app,make,msg=self.execute('{"params":{}}\n'*3,args=['--yes'],runner=Mock(side_effect=runner))
        self.assertEqual(0,code);self.assertEqual([(True,True)]*3,seen)
        code,app,make,msg=self.execute('',args=['--yes','--yes'])
        self.assertEqual(2,code);make.assert_not_called()

    def test_foreground_latch_is_kept_across_jobs(self):
        def runner(flow,args,_driver,_confirm,_result_observer=None):
            self.assertFalse(_confirm('approve'))
            _driver.inner.act=Mock(return_value={'type':'acted','activated_target':True})
            _driver.act('obs','app',{'name':'click'})
            return 0
        wrapped=Mock(side_effect=runner)
        code,app,make,msg=self.execute('{"params":{}}\n'*2,runner=wrapped)
        self.assertEqual(1,code);self.assertEqual(1,wrapped.call_count)
        self.assertIn('activation_observed','\n'.join(msg))

    def test_selector_failure_emits_packet_for_stopped_job_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            packet = Path(tmp)/'packet.json'
            doc = calculator_example()
            doc['steps'] = doc['steps'][2:3]
            doc['steps'][0]['selector']['identifier'] = 'OldOne'
            code, app, make, messages = self.execute('{"params":{}}\n'*2,
                doc=doc, args=['--repair-packet',str(packet)])
            self.assertEqual(1,code)
            self.assertEqual([],app.calls)
            saved=json.loads(packet.read_text())
            self.assertEqual('not_started',saved['effect'])
            sys.platform=='win32' or self.assertEqual(0o600,packet.stat().st_mode&0o777)  # Windows: profile ACLs
            results=[json.loads(m.removeprefix('HAEJO_BATCH_RESULT ')) for m in messages if m.startswith('HAEJO_BATCH_RESULT ')]
            self.assertEqual(1,len(results));self.assertEqual(str(packet),results[0]['repair_packet'])
            self.assertEqual(0,json.loads(messages[-1].removeprefix('HAEJO_BATCH_DONE '))['completed'])

    def test_invalid_packet_path_is_refused_before_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing=Path(tmp)/'existing';existing.write_text('preserve')
            for path in ('relative.json',str(existing),str(Path(tmp)/'missing'/'packet.json')):
                code,app,make,msg=self.execute('',args=['--repair-packet',path])
                self.assertEqual(2,code);make.assert_not_called()
            self.assertEqual('preserve',existing.read_text())


class VerifiedBoundaryTests(unittest.TestCase):
    def test_only_verified_previous_action_waives_initial_settle_and_still_observes(self):
        inner=Mock();inner.act.return_value={'type':'acted'}
        inner.wait_until.return_value={'type':'observation','tree':'done'}
        driver=BatchDriver(inner)
        driver.begin_job();driver.observe('app','tree_full')
        self.assertNotIn('_settle_after_action',inner.observe.call_args.kwargs)
        driver.act('obs','app',{'name':'click'})
        driver.wait_until('app',lambda t:t=='done')
        driver.begin_job();driver.observe('app','tree_full')
        self.assertFalse(inner.observe.call_args.kwargs['_settle_after_action'])
        self.assertEqual(2,inner.observe.call_count)
        # Only the initial observation gets the waiver, never an arbitrary read.
        driver.observe('app','tree_full')
        self.assertNotIn('_settle_after_action',inner.observe.call_args.kwargs)
        driver.act('new','app',{'name':'click'})
        driver.begin_job();driver.observe('app','tree_full')
        self.assertNotIn('_settle_after_action',inner.observe.call_args.kwargs)
    def test_timeout_does_not_mark_action_verified(self):
        inner=Mock();inner.act.return_value={'type':'acted'}
        inner.wait_until.return_value={'type':'timeout','last_obs':{'type':'observation','tree':'done'}}
        driver=BatchDriver(inner);driver.act('obs','app',{'name':'click'})
        driver.wait_until('app',lambda t:t=='done')
        self.assertFalse(driver.verified)
    def test_activation_allows_read_but_never_another_input(self):
        inner=Mock();inner.act.return_value={'type':'acted','activated_target':True}
        driver=BatchDriver(inner);driver.act('obs','app',{'name':'click'})
        driver.act('obs','app',{'name':'read'})
        denied=driver.act('obs','app',{'name':'click'})
        self.assertEqual('not_started',denied['effect']);self.assertEqual(2,inner.act.call_count)


class FramingTests(unittest.TestCase):
    def test_buffered_lines_and_clean_eof(self):
        read,write=os.pipe()
        try:
            os.write(write,b'one\ntwo\n');os.close(write);write=None
            reader=RequestLines(read)
            self.assertEqual('one',reader.read(1));self.assertEqual('two',reader.read(1))
            self.assertIsNone(reader.read(1))
        finally:
            os.close(read)
            if write is not None:os.close(write)
    def test_over_budget_and_idle_timeout(self):
        read,write=os.pipe()
        try:
            reader=RequestLines(read)
            with self.assertRaises(TimeoutError):reader.read(.001)
            os.write(write,b'12345\n')
            with patch('haejo.flow_batch.MAX_REQUEST_BYTES',4),self.assertRaises(ValueError):reader.read(1)
        finally:
            # Writer first: on Windows a thread may still be reading `read`,
            # and closing an fd under a pending read blocks until it returns.
            os.close(write);os.close(read)

if __name__=='__main__':unittest.main()
