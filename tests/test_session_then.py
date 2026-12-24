"""`session A --then B`: B's guide and observation follow A's checked result in one command."""
import errno
import json
import os
import sys
import unittest
from unittest.mock import Mock, patch

from haejo.flow_session import read_flow_line, run_session


def driver(target_tree='AXWindow'):
    d = Mock()
    d.capabilities = ()
    d._window_scope = None
    d.observe.return_value = {'type': 'observation', 'tree': target_tree}
    return d


class SessionThenTests(unittest.TestCase):
    def run_chain(self, args, flows, results, prepare=None):
        read, write = os.pipe()
        messages, ran = [], []
        pending = list(flows)

        def emit(line):
            messages.append(line)
            # The author answers each READY with that app's Flow, as an agent would.
            if line.startswith('HAEJO_SESSION_READY') and pending:
                os.write(write, (json.dumps(pending.pop(0)) + '\n').encode())

        outcomes = list(results)

        def run_flow(flow, flags, **kwargs):
            ran.append(flow.target)
            outcome = outcomes.pop(0)
            return outcome(**kwargs) if callable(outcome) else outcome

        drivers = []

        def make(flags):
            drivers.append(driver())
            if prepare:
                prepare(drivers[-1])
            return drivers[-1]

        with os.fdopen(read) as stream:
            code = run_session(args, make_driver=make, run_flow=run_flow, stdin=stream, emit=emit)
        os.close(write)
        return code, messages, ran, drivers

    @staticmethod
    def verified(**kwargs):
        kwargs['_run_state'].set('verified', 'verified', 'verification_observed')
        return 0

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_guided_chain_stops_at_fresh_unwitnessed_boundary(self):
        step = {'steps': [{'action': 'read', 'expect': 'ready'}]}
        guide = ['com.example.a', '--helper', '--guide', '--steps', '--then', 'com.example.b']
        with patch('haejo.flow_session.read_flow_line', wraps=read_flow_line) as read:
            code, messages, ran, drivers = self.run_chain(
                guide + ['--then', 'com.example.c'], [step, step, step], [self.verified, 0])
        self.assertEqual((1, ['com.example.a', 'com.example.b'], 2), (code, ran, read.call_count))
        self.assertEqual(['com.example.a', 'com.example.b'], [call.args[0] for call in drivers[0].observe.call_args_list])
        self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.example.c', messages)
        self.assertFalse(any(m.startswith('HAEJO_SESSION_RESUME') or 'NEXT com.example.c' in m for m in messages))
        self.assertTrue(messages[-1].startswith('session_then: inspect the receiving state'))
        drivers[0].close.assert_called_once()

    def run_real_chain(self, steps, *, tty=False):
        """The real replay, not a stand-in that sets `verified`; one step per READY."""
        from contextlib import nullcontext, redirect_stdout
        import io
        from haejo import cli
        from tests.test_flow_safety_defaults import Calculator
        calls = []

        class Reader(Calculator):
            capabilities, _window_scope = (), None

            def act(self, obs_id, target, action, **kwargs):
                calls.append(action['name'])
                return {'type': 'acted'} if action['name'] == 'read' else super().act(obs_id, target, action, **kwargs)

            def close(self):
                pass

        read, write = os.pipe()
        writer = os.fdopen(write, 'wb', buffering=0)
        self.addCleanup(writer.close)
        messages, pending = [], list(steps)

        def emit(line):
            messages.append(line)
            if not line.startswith('HAEJO_SESSION_READY'):
                return
            if not pending:
                writer.close()          # an unexpected stage fails instead of waiting
                return
            stage = pending.pop(0)
            if not isinstance(stage, dict) or 'steps' not in stage:
                stage = {'steps': stage if isinstance(stage, list) else [stage]}
            writer.write((json.dumps(stage) + '\n').encode())

        with (os.fdopen(read) as stream, redirect_stdout(io.StringIO()) as shown,
              patch('haejo.flow_session.flow_input_mode', return_value=nullcontext()),
              patch('haejo.flow_session.os.isatty', return_value=tty),
              patch.object(cli, '_indicator_for', return_value=nullcontext()),
              patch('haejo.menu_approval.enabled', return_value=False)):
            code = run_session(['com.apple.calculator', '--helper', '--guide', '--steps', '--then', 'com.apple.calculator'],
                               make_driver=lambda flags: Reader(), run_flow=cli._run_flow, stdin=stream, emit=emit)
        return code, messages, calls, shown.getvalue()

    READ_FIELD = {'role': 'ScrollArea', 'identifier': 'StandardInputView'}
    READ = {'action': 'read', 'selector': READ_FIELD, 'answers': True,
            'safety': {'effects': ['read'], 'reversibility': 'reversible',
                       'resource': {'object_type': 'value', 'scope': 'item'}}}
    CAPTURE = {**READ, 'captures': [{'name': 'result', 'field': READ_FIELD, 'attribute': 'Value'}]}

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_guided_chain_continues_after_a_real_read_only_stage(self):
        code, messages, _, _ = self.run_real_chain([self.CAPTURE, self.CAPTURE])
        self.assertEqual(0, code, messages)
        self.assertIn('HAEJO_SESSION_NEXT com.apple.calculator (2/2)', messages)

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_answers_only_read_is_explained_and_corrected_on_the_same_session(self):
        code, messages, calls, shown = self.run_real_chain([self.READ, self.CAPTURE, self.CAPTURE], tty=True)
        self.assertEqual((0, ['read', 'read']), (code, calls), messages)
        hint = next(m for m in messages if m.startswith('session_invalid_flow'))
        self.assertIn('steps[0]: This read returns no value', hint)
        self.assertIn('"captures":[{"name":"result"', hint)
        self.assertIn('HAEJO_SESSION_NEXT com.apple.calculator (2/2)', messages)
        self.assertIn('결과: 0', shown)

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_another_steps_check_does_not_cover_an_answers_only_read(self):
        plain = {k: v for k, v in self.READ.items() if k != 'answers'}
        wait = {'action': 'wait_until', 'until': {'contains': 'StandardInputView'}, 'timeout_s': 5, 'poll_s': 1}
        checked = {**plain, 'postcondition': {'field': self.READ_FIELD, 'equals': '0'}}
        for stage, index in (([wait, self.READ], 1), ([checked, self.READ], 1), ([self.READ, checked], 0),
                             ([{**self.READ, 'expect': ''}], 0), ([plain], 0)):
            with self.subTest(stage=stage):
                code, messages, calls, _ = self.run_real_chain([stage])
                self.assertEqual((2, []), (code, calls), messages)
                self.assertTrue(any(f'steps[{index}]: This read returns no value' in m for m in messages), messages)
        for stage in ([wait], [wait, plain], [checked, plain], [wait, self.CAPTURE]):
            with self.subTest(stage=stage):
                code, messages, _, _ = self.run_real_chain([stage, self.CAPTURE])
                self.assertEqual(0, code, messages)

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_a_refused_read_is_numbered_as_the_author_wrote_it(self):
        # The loop expands to three steps before the refused one.
        flow = {'schema': 2, 'name': 't', 'target': 'com.apple.calculator', 'params': {'n': '123'},
                'steps': [{**self.CAPTURE, 'for_each': '{{n}}'}, self.READ]}
        code, messages, calls, _ = self.run_real_chain([flow])
        self.assertEqual((2, []), (code, calls), messages)
        self.assertTrue(any('steps[1]: This read returns no value' in m for m in messages), messages)

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_an_answer_that_turns_out_empty_stops_the_chain(self):
        wait = {'action': 'wait_until', 'until': {'contains': 'StandardInputView'}, 'timeout_s': 5, 'poll_s': 1}
        absent = {'name': 'x', 'field': {'identifier': 'Nowhere'}, 'attribute': 'Value', 'optional': True}
        optional = {**self.READ, 'captures': [absent]}
        skipped = {**self.CAPTURE, 'skip_if': {'field': self.READ_FIELD, 'equals': '0'}}
        checked = {**self.READ, 'postcondition': {'field': self.READ_FIELD, 'equals': '0'}}
        bound = {'schema': 2, 'name': 't', 'target': 'com.apple.calculator', 'params': {'v': ''},
                 'steps': [wait, {**self.READ, 'expect': '{{v}}'}]}
        for stage in ([wait, optional], [checked, optional], [checked, skipped], bound):
            with self.subTest(stage=stage):
                code, messages, _, _ = self.run_real_chain([stage, self.CAPTURE])
                self.assertEqual(1, code, messages)
                self.assertFalse(any('HAEJO_SESSION_NEXT' in m for m in messages))
                self.assertTrue(any(m.startswith('session_read_returned_nothing') for m in messages), messages)
        # One value is enough, and an optional capture that finds one is an answer.
        both = {**self.READ, 'captures': [absent, *self.CAPTURE['captures']]}
        found = {**self.READ, 'captures': [{**self.CAPTURE['captures'][0], 'optional': True}]}
        for stage in ([wait, both], [wait, found]):
            code, messages, _, _ = self.run_real_chain([stage, self.CAPTURE])
            self.assertEqual(0, code, messages)

    def test_an_input_deadline_is_not_described_as_a_file_problem(self):
        from haejo.flow_errors import feedback
        self.assertIn('input deadline', feedback(TimeoutError('PRIVATE')))
        self.assertIn('file:', feedback(OSError(errno.ETIMEDOUT, 'PRIVATE')))
        self.assertIn('file:', feedback(PermissionError('PRIVATE')))

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_answers_only_read_from_a_pipe_says_nothing_was_sent(self):
        code, messages, calls, _ = self.run_real_chain([self.READ])
        self.assertEqual((2, []), (code, calls))
        self.assertIn('no UI input was sent', messages[-1])
        self.assertFalse(any('Do not resend' in m for m in messages))

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_answers_only_read_in_the_last_app_keeps_running(self):
        code, messages, calls, _ = self.run_real_chain([self.CAPTURE, self.READ])
        self.assertEqual((0, ['read', 'read']), (code, calls), messages)

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_guided_chain_keeps_nonzero_and_no_flow_codes_without_resume(self):
        step = {'steps': [{'action': 'read', 'expect': 'ready'}]}
        guide = ['com.example.a', '--helper', '--guide', '--steps', '--then', 'com.example.b']
        for payload, result, expected_code, expected_runs in (
            (step, 3, 3, ['com.example.a']), (step, None, 1, ['com.example.a']),
            ({'not_a_flow': 'PRIVATE'}, 0, 2, []),
        ):
            with self.subTest(payload=payload):
                code, messages, ran, drivers = self.run_chain(guide, [payload, step], [result])
                self.assertEqual((expected_code, expected_runs), (code, ran))
                drivers[0].observe.assert_called_once_with('com.example.a', 'tree_full')
                self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.example.b', messages)
                self.assertFalse(any(m.startswith(('HAEJO_SESSION_NEXT', 'HAEJO_SESSION_RESUME')) for m in messages))
                self.assertNotIn('PRIVATE', '\n'.join(messages))
        with patch('haejo.flow_session.read_flow_line', side_effect=ValueError('session_eof')) as read:
            code, messages, ran, _ = self.run_chain(guide, [], [])
        self.assertEqual((2, [], 1), (code, ran, read.call_count))
        self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.example.b', messages)

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_guided_chain_reports_untouched_destination_when_source_raises(self):
        messages = []
        with (patch('haejo.flow_session._run_one_session', side_effect=OSError('lost transport')) as stage,
              self.assertRaisesRegex(OSError, 'lost transport')):
            run_session(['com.example.a', '--helper', '--guide', '--steps', '--then', 'com.example.b'],
                        make_driver=None, run_flow=None, stdin=None, emit=messages.append)
        stage.assert_called_once()
        self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.example.b', messages)
        self.assertFalse(any(m.startswith(('HAEJO_SESSION_NEXT', 'HAEJO_SESSION_RESUME')) for m in messages))

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_checked_guided_chain_releases_previous_scope_before_pinning_the_destination(self):
        step = {'steps': [{'action': 'read', 'expect': 'ready'}]}
        order = []

        def prepare(d):
            d._window_scope = ('com.example.a', 7)

            def release():
                order.append('release')
                d._window_scope = None

            d.release_targets.side_effect = release

        def pin(driver, target, window):
            self.assertEqual(('com.example.b', 99), (target, window))
            order.append('pin')

        with patch('haejo.window_scope.bind_window', side_effect=pin):
            code, _, ran, drivers = self.run_chain(
                ['com.example.a', '--helper', '--guide', '--steps', '--then', 'com.example.b', '--window-id', '99'],
                [step, step], [self.verified, 0], prepare=prepare)
        self.assertEqual((0, ['com.example.a', 'com.example.b'], ['release', 'pin']), (code, ran, order))
        self.assertEqual(1, len(drivers))
        drivers[0].close.assert_called_once()

        def stuck(d):
            d._window_scope = ('com.example.a', 7)

        with patch('haejo.window_scope.bind_window') as bind:
            code, messages, ran, _ = self.run_chain(
                ['com.example.a', '--helper', '--guide', '--steps', '--then', 'com.example.b', '--window-id', '99'],
                [step, step], [self.verified, 0], prepare=stuck)
        bind.assert_not_called()
        self.assertEqual((1, ['com.example.a']), (code, ran))
        self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.example.b', messages)
        self.assertFalse(any(m.startswith(('HAEJO_SESSION_NEXT', 'HAEJO_SESSION_RESUME')) for m in messages))

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS guided chain')
    def test_scoped_guided_source_and_final_stage_keep_legacy_exit(self):
        step = {'steps': [{'action': 'read'}]}
        with patch('haejo.window_scope.bind_window', return_value=None):
            code, messages, ran, _ = self.run_chain(
                ['com.example.a', '--helper', '--guide', '--steps', '--window-id', '9', '--then', 'com.example.b'],
                [step, step], [0, 0])
        self.assertEqual((0, ['com.example.a', 'com.example.b']), (code, ran))
        self.assertIn('HAEJO_SESSION_NEXT com.example.b (2/2)', messages)

    def test_second_app_follows_the_first_result_in_the_same_command(self):
        step = {'steps': [{'action': 'read'}]}
        code, messages, ran, drivers = self.run_chain(
            ['com.example.a', '--helper', '--steps', '--then', 'com.example.b'], [step, step], [0, 0])
        self.assertEqual(0, code)
        self.assertEqual(['com.example.a', 'com.example.b'], ran)
        ready = [m for m in messages if m.startswith('HAEJO_SESSION_READY')]
        self.assertEqual(['target=com.example.a', 'target=com.example.b'], [m.split()[-1] for m in ready])
        nxt = messages.index('HAEJO_SESSION_NEXT com.example.b (2/2)')
        self.assertLess(messages.index(ready[0]), nxt)
        self.assertLess(nxt, messages.index(ready[1]))
        # One helper channel per process: every app uses it; it closes once at the end.
        self.assertEqual(1, len(drivers))
        drivers[0].close.assert_called_once()
        self.assertEqual(['com.example.a', 'com.example.b'],
                         [c.args[0] for c in drivers[0].observe.call_args_list])

    def test_failure_stops_before_later_apps(self):
        step = {'steps': [{'action': 'read'}]}
        code, messages, ran, drivers = self.run_chain(
            ['com.example.a', '--helper', '--steps', '--then', 'com.example.b'], [step, step], [1])
        self.assertEqual(1, code)
        self.assertEqual(['com.example.a'], ran)
        self.assertEqual(1, len(drivers))
        drivers[0].close.assert_called_once()
        self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.example.b', messages)
        # The rest of the chain is one command away, starting at the app that stopped.
        self.assertEqual('HAEJO_SESSION_RESUME after handling the failure above, continue from this app: '
                         'haejo session com.example.a --helper --steps --then com.example.b', messages[-1])

    def test_resume_starts_at_the_middle_app_and_keeps_its_options(self):
        step = {'steps': [{'action': 'read'}]}
        _, messages, ran, _ = self.run_chain(
            ['com.example.a', '--helper', '--steps', '--then', 'com.example.b',
             '--then', 'com.example.c', '--document', '/tmp/x y.txt'], [step, step], [0, 1])
        self.assertEqual(['com.example.a', 'com.example.b'], ran)
        self.assertEqual("HAEJO_SESSION_RESUME after handling the failure above, continue from this app: "
                         "haejo session com.example.b --helper --steps --then com.example.c --document '/tmp/x y.txt'",
                         messages[-1])

    def test_flags_are_inherited_and_misuse_is_refused(self):
        step = {'steps': [{'action': 'read'}]}
        code, _, ran, _ = self.run_chain(
            ['com.example.a', '--helper', '--steps', '--then', 'com.example.b', '--then', 'com.example.c'],
            [step, step, step], [0, 0, 0])
        self.assertEqual((0, ['com.example.a', 'com.example.b', 'com.example.c']), (code, ran))
        for bad in (['com.example.a', '--helper', '--then'], ['com.example.a', '--helper', '--then', '--steps'],
                    ['com.example.a', '--helper'] + ['--then', 'com.example.b'] * 4):
            code, messages, ran, drivers = self.run_chain(bad, [], [])
            self.assertEqual(2, code, bad)
            self.assertEqual([], drivers)
            self.assertTrue(messages[-1].startswith('session_then:'), messages)

    def test_window_pin_ends_with_its_app(self):
        step = {'steps': [{'action': 'read'}]}
        released = []

        def make_pinned(d):
            d._window_scope = ('com.example.a', 7)
            def release():
                released.append(True); d._window_scope = None
                return {'type': 'targets_released', 'observation_invalidated': True}
            d.release_targets.side_effect = release
        code, _, ran, drivers = self.run_chain(
            ['com.example.a', '--helper', '--steps', '--then', 'com.example.b'], [step, step], [0, 0],
            prepare=make_pinned)
        self.assertEqual((0, ['com.example.a', 'com.example.b'], [True]), (code, ran, released))

        def make_stuck(d):
            d._window_scope = ('com.example.a', 7)
        code, messages, ran, _ = self.run_chain(
            ['com.example.a', '--helper', '--steps', '--then', 'com.example.b'], [step, step], [0, 0],
            prepare=make_stuck)
        self.assertEqual((1, ['com.example.a']), (code, ran))
        self.assertIn('HAEJO_SESSION_STOPPED later apps not started: com.example.b', messages)
        self.assertTrue(messages[-1].startswith('HAEJO_SESSION_RESUME com.example.a already finished its task'), messages)

    def test_save_failure_after_the_task_resumes_with_the_next_app(self):
        step = {'steps': [{'action': 'read'}]}
        with patch('haejo.storage.write_private', side_effect=OSError('disk')):
            code, messages, ran, _ = self.run_chain(
                ['com.example.a', '--helper', '--steps', '--save', '/tmp/never-written.json', '--then', 'com.example.b'],
                [step, step], [0, 0])
        self.assertEqual((1, ['com.example.a']), (code, ran))
        self.assertEqual('HAEJO_SESSION_RESUME com.example.a already finished its task; continue with the next app: '
                         'haejo session com.example.b --helper --steps', messages[-1])

    def test_windows_chain_reads_every_flow_through_one_reader(self):
        import haejo.flow_session as fs
        made = []
        real = fs._windows_reader

        def counting(fd, **kw):
            made.append(fd); return real(fd, **kw)
        step = {'steps': [{'action': 'read'}]}
        with patch.object(fs.sys, 'platform', 'win32'), patch.object(fs, '_windows_reader', counting), \
                patch.object(fs, 'flow_input_mode', lambda fd: __import__('contextlib').nullcontext()):
            code, _, ran, _ = self.run_chain(['com.example.a', '--steps', '--then', 'com.example.b'],
                                             [step, step], [0, 0])
        self.assertEqual((0, ['com.example.a', 'com.example.b']), (code, ran))
        self.assertEqual(1, len(made))
        self.assertEqual({}, fs._CHAIN_READER)


if __name__ == '__main__':
    unittest.main()
