"""A stopped run tells the person what to do, and never invites a repeated input."""
try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
import sys
import unittest
from unittest.mock import patch

from haejo import cli, failure_guidance
from haejo.agent import Agent
from haejo.command_help import calculator_example
from haejo.flow import Flow, _closed_save_panel
from tests.test_flow_safety_defaults import Calculator

SAFE = '다시 실행해도 돼요'
SENT = '이미 보낸 입력이 있어요'
UNSURE = '입력이 전달됐는지 확실하지 않아요'
EARLIER = '앞에서 이미 입력을 보냈을 수 있어요'


class Refusing(Calculator):
    """Accepts `after` inputs, then answers every other one with `reply`."""

    def __init__(self, after, **reply):
        super().__init__()
        self.after, self.reply = after, {'type': 'error', **reply}

    def act(self, *args, **kwargs):
        if len(self.calls) < self.after:
            return super().act(*args, **kwargs)
        return dict(self.reply)


class Unreadable(Calculator):
    def __init__(self, **reply):
        super().__init__()
        self.reply = {'type': 'error', **reply}

    def observe(self, *args, **kwargs):
        return dict(self.reply)


class FailureGuidanceTests(unittest.TestCase):
    def test_saving_into_an_empty_folder_says_why_and_what_to_do(self):
        def row(code):
            return {"status": "error", "step": 4, "action": "click", "detail": {
                "type": "error", "error": "host_evidence_preparation_failed", "effect": "not_started",
                "detail": f"SnapshotUnavailable: {code}"}}
        cause, todo = failure_guidance.explain(row("snapshot_save_folder_empty"))
        self.assertIn("보이는 파일이 없어", cause)
        self.assertIn("저장 창에서 직접 저장하거나 취소", todo)
        self.assertIn("파일이 하나라도 있는 폴더", todo)
        self.assertEqual(("", ""), failure_guidance.explain(row("snapshot_save_panel_unavailable")))

    def advice(self, output):
        """The one line of advice a whole command printed."""
        lines = [line for line in output.splitlines() if line.startswith('다음에 할 일: ')]
        self.assertEqual(1, len(lines), output)
        return lines[0]

    def stop(self, app, names=('One', 'Two'), steps=None, safety_defaults=True):
        recipe = calculator_example()
        if not safety_defaults:
            del recipe['safety_defaults']
        shown = ''
        recipe['steps'] = []
        for name in names:
            shown += {'One': '1', 'Two': '2'}.get(name, '9')
            recipe['steps'].append({'action': 'click', 'selector': {'identifier': name},
                                    'intent_text': f'{name} 누르기', 'postcondition': {'equals': shown}})
        recipe['steps'] = steps or recipe['steps']
        flow, output, results = Flow.from_json(json.dumps(recipe)), io.StringIO(), []
        with (patch.object(cli, '_make_driver', return_value=app),
              patch.object(cli, '_indicator_for', return_value=nullcontext()),
              patch('haejo.menu_approval.enabled', return_value=False),
              redirect_stdout(output), redirect_stderr(io.StringIO())):
            self.assertEqual(1, cli._run_flow(flow, [], _on_result=results.append))
        lines = output.getvalue().splitlines()
        self.assertTrue(lines[-2].startswith('failed: {'), lines)   # tools parse this line
        self.assertTrue(lines[-1].startswith('다음에 할 일: '), lines)
        return lines[-1], Agent.__new__(Agent)._to_turn(flow, results[0]).say

    def test_the_same_error_is_safe_to_rerun_only_before_any_input(self):
        for after, expected in ((0, SAFE), (1, SENT)):
            for said in self.stop(Refusing(after, error='stale_observation', effect='not_started')):
                with self.subTest(after=after, said=said):
                    self.assertIn(expected, said)
                    self.assertEqual(1, sum(word in said for word in (SAFE, SENT, UNSURE)))

    def test_a_missing_element_after_a_click_does_not_invite_a_rerun(self):
        for names, expected in ((('Nope',), SAFE), (('One', 'Nope'), SENT)):
            for said in self.stop(Calculator(), names):
                with self.subTest(names=names, said=said):
                    self.assertIn(expected, said)
                    self.assertIn('그 항목이 보이는 화면인지 확인하세요', said)

    def test_a_driver_error_of_unknown_effect_is_not_called_unsent(self):
        for said in self.stop(Refusing(0, error='action_failed', effect='unknown',
                                       detail='AXPress failed (-25204)')):
            self.assertIn(UNSURE, said)
            self.assertNotIn('AXPress', said)

    def test_a_front_app_macos_did_not_allow_is_named_as_the_reason(self):
        for said in self.stop(Refusing(0, error='action_failed', effect='not_started',
                                       reason_code='menu_preparation_failed', detail='user focus not allowed')):
            self.assertIn('지금 맨 앞에 있는 앱도 추가하세요', said)
            self.assertIn(SAFE, said)
            self.assertNotIn('user focus', said)

    def test_a_save_panel_without_content_is_not_called_a_wrong_screen(self):
        # 27.3 with TextEdit allowed by itself: the sheet is there, its content is not.
        window = '0 Window  Title: "무제", Identifier: "_NS:31" [focused]\n  1 TextArea  Value: 글\n'
        sheet = '  2 Sheet  Description: 저장, Identifier: save-panel'
        self.assertTrue(_closed_save_panel(window + sheet))
        self.assertTrue(_closed_save_panel(window + sheet + '\n  3 Button  Title: 옆'))
        self.assertFalse(_closed_save_panel(window + sheet + '\n    3 Button  Title: 저장, Identifier: OKButton'))
        self.assertFalse(_closed_save_panel(window))
        app = Calculator()
        seen = app.observe
        app.observe = lambda *a, **k: {**seen(*a, **k), 'tree': window + sheet}
        line, said = self.stop(app, ('Nope',))
        self.assertIn('직접 저장하거나 취소하세요', line)
        for text in (line, said):
            self.assertIn('macOS가 그 내용을 읽게 해 주지 않았어요', text)
            self.assertNotIn('Flow가 찾는 이름', text)

    def test_an_app_that_cannot_be_read_says_what_to_check(self):
        for reply, expected in (
                ({'error': 'target_not_found', 'detail': 'Calculator'}, '앱이 켜져 있는지'),
                ({'error': 'target_not_found', 'reason': 'screen_locked'}, '화면 잠금을 푸세요'),
                ({'error': 'no_window_content'}, '앱 창이 열려 있는지')):
            for said in self.stop(Unreadable(**reply)):
                with self.subTest(reply=reply, said=said):
                    self.assertIn(expected, said)
                    self.assertIn(SAFE, said)

    def test_a_korean_driver_detail_and_the_dialog_hint_are_kept(self):
        app = Unreadable(error='target_not_found', detail='켜진 앱: 메모, 계산기')
        self.assertIn('켜진 앱: 메모, 계산기. ', self.stop(app)[1])
        app = Unreadable(error='no_window_content', detail='저장 대화상자가 열려 있습니다')
        line, said = self.stop(app)
        self.assertIn('대화상자 닫아줘', said)
        self.assertNotIn('저장 대화상자', line)      # the CLI line is fixed words

    def test_a_wait_names_the_error_that_stopped_it(self):
        row = {'step': 0, 'action': 'wait_until', 'status': 'error', 'error': 'wait_observation_failed',
               'detail': {'type': 'error', 'error': 'app_control_not_allowed'}}
        self.assertIn('허용하지 않았어요', failure_guidance.explain(row)[0])

    def test_an_unlisted_error_still_says_whether_to_rerun(self):
        for said in self.stop(Refusing(1, error='something_new', effect='not_started')):
            self.assertIn(SENT, said)
        self.assertIn('오류 코드: something_new', self.stop(Refusing(1, error='something_new', effect='not_started'))[0])
        line = self.stop(Refusing(1, error='Secret text 12', effect='not_started'))[0]
        self.assertNotIn('Secret', line)             # only a code may be named

    def test_a_flow_refused_before_it_starts_is_not_called_safe_to_rerun(self):
        click = {'action': 'click', 'selector': {'identifier': 'One'}, 'intent_text': '누르기'}
        typed = {'action': 'type_text', 'params': {'text': '1'}, 'intent_text': '입력'}
        for step, defaults, expected in ((click, False, 'safety를 채우세요'),
                                         (typed, True, 'postcondition(실행한 뒤'),
                                         ({**click, 'action': 'drag', 'params': {'from': {'x': 1, 'y': 1}, 'to': {'x': 9, 'y': 9}, 'duration': 0.5}}, True, 'Flow를 고치세요')):
            for said in self.stop(Calculator(), steps=[step], safety_defaults=defaults):
                with self.subTest(expected=expected, said=said):
                    self.assertIn(expected, said)
                    self.assertIn('그대로 다시 실행하면 같은 이유로', said)
                    self.assertNotIn(SAFE, said)
                    self.assertNotIn('중간에', said)

    def test_a_refused_part_still_warns_about_the_parts_before_it(self):
        from haejo.flow import ReplayResult
        result = ReplayResult()
        result.ok, result.log = False, [{'status': 'error', 'error': 'contract_required', 'effect': 'not_started'}]
        self.assertIn('앞에서 이미 입력을', failure_guidance.next_step(result, earlier=True))

    def test_every_refusal_of_a_flow_as_written_has_words(self):
        import ast
        import inspect
        from haejo import flow
        source = inspect.getsource(flow)
        # From the schema check up to the first screen read, and the check after it.
        start = source.index('error="unsupported_schema"')
        end = source.index('def seen_in_front', start)
        codes = set()
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'record'
                    and start < sum(map(len, source.splitlines(True)[:node.lineno])) and
                    sum(map(len, source.splitlines(True)[:node.lineno - 1])) < end):
                codes |= {k.value.value for k in node.keywords
                          if k.arg == 'error' and isinstance(k.value, ast.Constant)}
                # Said where it is known, or the advice calls the effect unsure.
                fields = {k.arg: getattr(k.value, 'value', None) for k in node.keywords}
                if 'stage' not in fields:
                    self.assertIn(fields.get('effect'), ('not_started', 'none'), fields)
        self.assertIn('contract_required', codes)
        self.assertEqual(set(), codes - set(failure_guidance._REFUSED_WORDS))

    def test_every_stop_names_a_cause(self):
        for error in ('wait_timeout', 'window_list_unavailable', 'application_process_unavailable', 'target_busy',
                      'input_busy', 'indicator_unavailable', 'observation_unavailable', 'contract_invalidated'):
            with self.subTest(error=error):
                line = self.stop(Unreadable(error=error))[0]
                self.assertNotIn('오류 코드', line)
                self.assertFalse(line.startswith('다음에 할 일: 아직'), line)

    def test_an_unconfirmed_change_or_a_closed_app_does_not_invite_a_rerun(self):
        from haejo.flow import ReplayResult
        for row in ({'error': 'commit_unverified', 'effect': 'unknown'},
                    {'error': 'x', 'target_terminated': True}):
            result = ReplayResult()
            result.ok = False
            result.log = [{'status': 'error', 'step': 0, 'action': 'click', **row}]
            output = io.StringIO()
            with (patch.object(cli, '_make_driver', return_value=Calculator()),
                  patch.object(cli, '_indicator_for', return_value=nullcontext()),
                  patch('haejo.menu_approval.enabled', return_value=False),
                  patch('haejo.cli.replay', return_value=result, create=True),
                  patch('haejo.flow.replay', return_value=result),
                  redirect_stdout(output), redirect_stderr(io.StringIO())):
                cli._run_flow(Flow.from_json(json.dumps(calculator_example())), [])
            with self.subTest(row=row):
                self.assertNotIn(SAFE, self.advice(output.getvalue()))
                self.assertNotIn('failed: {', output.getvalue())

    FIELD = {'role': 'ScrollArea', 'identifier': 'StandardInputView'}

    def test_a_run_that_only_read_is_not_called_uncertain(self):
        read = {'action': 'read', 'selector': self.FIELD, 'intent_text': '값 읽기'}
        absent = {'name': 'x', 'field': {'identifier': 'Nowhere'}, 'attribute': 'Value'}
        with patch.object(Calculator, 'act', lambda self, *a, **k: {'type': 'acted'}):
            for step in ({**read, 'postcondition': {'field': self.FIELD, 'equals': '9'}},
                         {**read, 'expect': 'Nowhere'}, {**read, 'captures': [absent]}):
                for said in self.stop(Calculator(), steps=[step]):
                    with self.subTest(step=step, said=said):
                        self.assertIn(SAFE, said)
                        self.assertNotIn('동작은 했는데', said)

    def test_a_question_the_ai_did_not_answer_sent_nothing(self):
        click = calculator_example()['steps'][2]
        ask = {'action': 'decide', 'params': {'question': '한 줄 인사말', 'compose': True, 'into': 'line'}}

        def silent(*_):
            return None
        silent.compose = silent
        with patch('haejo.judge.model_decider', return_value=silent):
            for said in self.stop(Calculator(), steps=[ask]):
                self.assertIn(SAFE, said)
                self.assertNotIn('오류 코드', said)
            self.assertIn('쓸 수 있는 답을 받지 못했어요', self.stop(Calculator(), steps=[ask])[0])
            for said in self.stop(Calculator(), steps=[click, ask]):   # the click before it still counts
                self.assertIn(SENT, said)
                self.assertNotIn(SAFE, said)
        for code in ('decision_unavailable', 'decision_failed', 'decision_invalid'):
            self.assertTrue(failure_guidance.explain({'action': 'decide', 'error': code})[0])

    def test_a_disabled_control_was_not_pressed(self):
        class Disabled(Calculator):
            @property
            def tree(self):
                return super().tree.replace('Button  Identifier: One', 'Button [disabled]  Identifier: One')
        app = Disabled()
        for said in self.stop(app, ('One',)):
            self.assertIn('비활성 상태', said)
            self.assertIn(SAFE, said)
        self.assertEqual([], app.calls)

    def test_a_read_after_a_click_still_reports_the_click(self):
        click = calculator_example()['steps'][2]
        read = {'action': 'read', 'selector': self.FIELD, 'intent_text': '값 읽기', 'expect': 'Nowhere'}

        class Reading(Calculator):
            def act(self, obs_id, target, action, **kwargs):
                return ({'type': 'acted'} if action['name'] == 'read'
                        else super().act(obs_id, target, action, **kwargs))
        for said in self.stop(Reading(), steps=[click, read]):
            self.assertNotIn(SAFE, said)

    def repaired(self, *, fail_resumed):
        """One is pressed, OldTwo is repaired to Two, and the rest continues."""
        from haejo.auto_repair import AutoRepair
        from haejo.flow_batch import BatchDriver
        from tests.test_auto_repair import recipe, response
        from tests.test_flow_batch import SignedCalculator

        class App(SignedCalculator):
            def act(self, *args, **kwargs):
                if self.calls and fail_resumed:
                    return {'type': 'error', 'error': 'stale_observation', 'effect': 'not_started'}
                return super().act(*args, **kwargs)
        app, output = App(), io.StringIO()
        with (patch.object(cli, '_indicator_for', return_value=nullcontext()),
              redirect_stdout(output), redirect_stderr(io.StringIO())):
            code, _ = AutoRepair(chooser=lambda *_: response()).run(
                recipe(), {}, ['--helper'], driver=BatchDriver(app), run_flow=cli._run_flow, emit=print)
        self.assertIn('HAEJO_AUTO_REPAIR_RESUME', output.getvalue())
        return code, app, output.getvalue()

    def test_a_repaired_run_remembers_the_input_sent_before_the_repair(self):
        code, app, output = self.repaired(fail_resumed=True)
        self.assertEqual((1, 1), (code, len(app.calls)))
        self.assertIn(EARLIER, self.advice(output))
        self.assertNotIn(SAFE, output)

    def test_a_run_that_repair_completes_gives_no_failure_advice(self):
        code, _, output = self.repaired(fail_resumed=False)
        self.assertEqual(0, code)
        self.assertNotIn('다음에 할 일', output)

    def test_a_repair_that_is_refused_advises_once(self):
        from haejo.auto_repair import AutoRepair
        from haejo.flow_batch import BatchDriver
        from tests.test_auto_repair import recipe, response
        from tests.test_flow_batch import SignedCalculator
        output = io.StringIO()
        with (patch.object(cli, '_indicator_for', return_value=nullcontext()),
              redirect_stdout(output), redirect_stderr(io.StringIO())):
            code, _ = AutoRepair(chooser=lambda *_: response('{"candidate":null}')).run(
                recipe(), {}, ['--helper'], driver=BatchDriver(SignedCalculator()), run_flow=cli._run_flow, emit=print)
        self.assertEqual(1, code)
        self.assertIn(SENT, self.advice(output.getvalue()))

    def batch(self, rows, flags=()):
        import os
        import tempfile
        from haejo.flow_batch import run_batch
        from tests.test_flow_batch import HELPER, SignedCalculator
        recipe = calculator_example()
        recipe['params'] = {'key': 'One'}
        recipe['steps'] = [{'action': 'click', 'selector': {'identifier': '{{key}}'}, 'intent_text': '누르기',
                            'postcondition': {'contains': 'StandardInputView'}}]
        app, output = SignedCalculator(), io.StringIO()
        app.close = lambda: None
        read, write = os.pipe()
        os.write(write, ''.join(json.dumps({'params': {'key': key}}) + '\n' for key in rows).encode())
        os.close(write)
        with (tempfile.NamedTemporaryFile('w', suffix='.json') as file, os.fdopen(read) as stream,
              patch.object(cli, '_indicator_for', return_value=nullcontext()),
              redirect_stdout(output), redirect_stderr(io.StringIO())):
            json.dump(recipe, file)
            file.flush()
            code = run_batch([file.name, *HELPER, *flags], make_driver=lambda _: app,
                             run_flow=cli._run_flow, stdin=stream, emit=print)
        return code, app, output.getvalue()

    def test_a_later_batch_row_does_not_invite_running_the_batch_again(self):
        for flags in ((), ('--auto-repair', 'codex')):
            for rows, expected in ((('Nope',), SAFE), (('One', 'Nope'), EARLIER)):
                with self.subTest(rows=rows, flags=flags):
                    code, app, output = self.batch(rows, flags)
                    self.assertEqual((1, len(rows) - 1), (code, len(app.calls)), output)
                    self.assertIn(expected, self.advice(output))

    @unittest.skipIf(sys.platform == 'win32', 'signed macOS chain')
    def test_a_later_app_of_a_chain_does_not_invite_running_it_again(self):
        from tests.test_session_then import SessionThenTests
        chain = SessionThenTests()
        self.addCleanup(chain.doCleanups)
        missing = {**chain.READ, 'selector': {'identifier': 'Nope'}}
        for stages, expected in (([missing], SAFE), ([chain.CAPTURE, missing], EARLIER)):
            missing_first = {**missing, 'captures': chain.CAPTURE['captures']}
            stages = [missing_first if stage is missing else stage for stage in stages]
            with self.subTest(stages=len(stages)):
                code, messages, _, shown = chain.run_real_chain(stages)
                self.assertEqual(1, code, messages)
                self.assertIn(expected, self.advice(shown))

    def test_a_stop_inside_a_branch_is_reported_not_raised(self):
        from haejo.flow import ReplayResult
        flow = Flow.from_json(json.dumps(calculator_example()))
        result = ReplayResult()
        result.ok = False
        result.log = [{'status': 'error', 'step': 50, 'branch': 'a', 'action': 'click', 'error': 'target_missing'}]
        self.assertIn('조건별 작업', Agent.__new__(Agent)._to_turn(flow, result).say)


if __name__ == '__main__':
    unittest.main()
