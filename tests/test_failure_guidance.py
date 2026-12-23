"""A stopped run tells the person what to do, and never invites a repeated input."""
try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

from haejo import cli
from haejo.agent import Agent
from haejo.command_help import calculator_example
from haejo.flow import Flow
from tests.test_flow_safety_defaults import Calculator

SAFE = '다시 실행해도 돼요'
SENT = '이미 보낸 입력이 있어요'
UNSURE = '입력이 전달됐는지 확실하지 않아요'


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
    def stop(self, app, names=('One', 'Two')):
        recipe = calculator_example()
        shown = ''
        recipe['steps'] = []
        for name in names:
            shown += {'One': '1', 'Two': '2'}.get(name, '9')
            recipe['steps'].append({'action': 'click', 'selector': {'identifier': name},
                                    'intent_text': f'{name} 누르기', 'postcondition': {'equals': shown}})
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

    def test_an_unlisted_error_still_says_whether_to_rerun(self):
        for said in self.stop(Refusing(1, error='something_new', effect='not_started')):
            self.assertIn(SENT, said)


if __name__ == '__main__':
    unittest.main()
