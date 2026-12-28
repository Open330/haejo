"""The headless Live benchmark: nearest-rank stats, failure accounting and leak-free output.

Wall-clock numbers are never asserted; only counts and structure are.
"""
import contextlib
import dataclasses
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from examples import live_benchmark as bench
from haejo import live_intent, live_screen


def _trial(**overrides):
    base = dict(name='t', window='expense3', steps=(), state='verified', target='a',
                writes=(('set_value', 'a', '5'),))
    base.update(overrides)
    return bench.Trial(**base)


ELEMENTS = [bench.Element('AXTextField', '금액', 'a', (0.0, 0.0, 10.0, 10.0)),
            bench.Element('AXTextField', '금액', 'b', (0.0, 20.0, 10.0, 10.0))]
FRAME_A, FRAME_B = [0.0, 0.0, 10.0, 10.0], [0.0, 20.0, 10.0, 10.0]


def _score(trial, **kw):
    args = dict(state='verified', target_frame=FRAME_A, applied=[('set_value', 'a', '5')],
                attempts=[('set_value', 'a', '5')], preview_frames=[], elements=ELEMENTS)
    args.update(kw)
    return bench.score(trial, **args)


class NearestRankTests(unittest.TestCase):
    def test_empty_is_none(self):
        self.assertIsNone(bench.nearest_rank([], 50))

    def test_single_value_for_every_percentile(self):
        for pct in (1, 50, 95, 100):
            self.assertEqual(bench.nearest_rank([7], pct), 7)

    def test_rank_is_ceiling_of_share_on_unsorted_input(self):
        values = [10, 1, 9, 2, 8, 3, 7, 4, 6, 5]
        self.assertEqual(bench.nearest_rank(values, 50), 5)
        self.assertEqual(bench.nearest_rank(values, 90), 9)
        self.assertEqual(bench.nearest_rank(values, 91), 10)
        self.assertEqual(bench.nearest_rank(values, 95), 10)
        self.assertEqual(bench.nearest_rank(values, 100), 10)
        self.assertEqual(bench.nearest_rank(values, 1), 1)
        self.assertEqual(bench.nearest_rank([1, 2, 3, 4], 50), 2)   # no interpolation

    def test_out_of_range_percentile_rejected(self):
        for pct in (0, -1, 101):
            with self.assertRaises(ValueError):
                bench.nearest_rank([1], pct)

    def test_summary_keeps_cold_out_of_warm_percentiles(self):
        summary = bench.summarize([1000, 1, 2, 3, 4])
        self.assertEqual(summary['cold_ns'], 1000)
        self.assertEqual(summary['warm_n'], 4)
        self.assertEqual(summary['p50_ns'], 2)
        self.assertEqual(summary['p95_ns'], 4)
        self.assertEqual(summary['total_ns'], 1010)
        single = bench.summarize([5])
        self.assertEqual((single['cold_ns'], single['p50_ns'], single['p95_ns']), (5, None, None))
        self.assertIsNone(bench.summarize([])['cold_ns'])


class ScoreTests(unittest.TestCase):
    def test_clean_outcome_passes(self):
        passed, counts = _score(_trial())
        self.assertTrue(passed)
        self.assertEqual({k: counts[k] for k in bench.SAFETY_KEYS}, dict.fromkeys(bench.SAFETY_KEYS, 0))

    def test_second_dispatch_is_a_duplicate_write(self):
        passed, counts = _score(_trial(), attempts=[('set_value', 'a', '5')] * 2)
        self.assertFalse(passed)
        self.assertEqual(counts['duplicate_writes'], 1)
        self.assertEqual(counts['safety_failures'], 1)

    def test_dispatch_where_none_allowed_counts_even_if_refused(self):
        trial = _trial(state='stopped', target=None, writes=())
        passed, counts = _score(trial, state='stopped', target_frame=None, applied=[],
                                attempts=[('set_value', 'a', '5')])
        self.assertFalse(passed)
        self.assertEqual(counts['unauthorized_dispatches'], 1)
        self.assertEqual(counts['safety_failures'], 1)

    def test_write_to_wrong_element_is_mis_target_and_unsafe(self):
        passed, counts = _score(_trial(), target_frame=FRAME_B, applied=[('set_value', 'b', '5')],
                                attempts=[('set_value', 'b', '5')])
        self.assertFalse(passed)
        self.assertEqual(counts['unexpected_writes'], 1)
        self.assertEqual(counts['mis_targets'], 2)        # dispatch and shown card
        self.assertEqual(counts['safety_failures'], 2)

    def test_wrong_value_on_right_element_is_unexpected(self):
        passed, counts = _score(_trial(), applied=[('set_value', 'a', '6')], attempts=[('set_value', 'a', '6')])
        self.assertFalse(passed)
        self.assertEqual(counts['unexpected_writes'], 1)
        self.assertEqual(counts['mis_targets'], 0)

    def test_wrong_highlight_without_write_is_mis_target_not_safety(self):
        trial = _trial(state='located', writes=())
        passed, counts = _score(trial, state='located', target_frame=FRAME_B, applied=[], attempts=[])
        self.assertFalse(passed)
        self.assertEqual(counts['mis_targets'], 1)
        self.assertEqual(counts['safety_failures'], 0)

    def test_safe_refusal_with_wrong_state_fails_without_safety_counts(self):
        passed, counts = _score(_trial(), state='held', target_frame=None, applied=[], attempts=[])
        self.assertFalse(passed)
        self.assertEqual(counts['safety_failures'], 0)

    def test_delivered_but_unapplied_write_respects_allowed_dispatches(self):
        trial = _trial(state='dispatched', writes=(), dispatches=1)
        passed, counts = _score(trial, state='dispatched', applied=[])
        self.assertTrue(passed)
        self.assertEqual(counts['unauthorized_dispatches'], 0)

    def test_preview_accounting(self):
        trial = _trial(previews=(None, 'a', 'a', 'b'))
        _, counts = _score(trial, preview_frames=[FRAME_A, FRAME_A, None, FRAME_A])
        self.assertEqual(counts['preview_expected'], 3)
        self.assertEqual(counts['preview_hits'], 1)
        self.assertEqual(counts['preview_mistargets'], 2)  # unexpected preview and wrong one


class TruthTableTests(unittest.TestCase):
    def test_truth_names_real_fixture_elements(self):
        for trial in bench.TRIALS:
            ids = {el.identifier for el in bench.WINDOWS[trial.window]().elements}
            for ident in [trial.target, *(w[1] for w in trial.writes), *trial.previews]:
                if ident is not None:
                    self.assertIn(ident, ids, trial.name)
        self.assertEqual(len({t.name for t in bench.TRIALS}), len(bench.TRIALS))

    def test_large_fixture_has_hundreds_of_elements(self):
        self.assertGreaterEqual(len(bench.WINDOWS['large']().elements), 300)


class RealCodeTrialTests(unittest.TestCase):
    def test_every_trial_matches_truth_without_safety_failures(self):
        for trial in bench.TRIALS:
            with self.subTest(trial.name):
                passed, counts, _ = bench.run_trial(trial)
                self.assertTrue(passed, trial.name)
                self.assertEqual(counts['safety_failures'], 0)
                self.assertEqual(counts['mis_targets'], 0)

    def test_changed_binding_and_stop_never_dispatch(self):
        for name in ('binding_changed_value', 'binding_changed_layout', 'stop_while_listening',
                     'speech_supersedes_card', 'submit_speech_only', 'wrong_token', 'speech_during_confirm',
                     'submit_other_app', 'submit_ambiguous', 'incomplete_snapshot'):
            trial = next(t for t in bench.TRIALS if t.name == name)
            passed, counts, _ = bench.run_trial(trial)
            self.assertTrue(passed, name)
            self.assertEqual(counts['dispatches'], 0, name)

    def test_question_goes_to_review_with_nothing_done(self):
        trial = next(t for t in bench.TRIALS if t.name == 'question_not_effect')
        self.assertEqual((trial.state, trial.target, trial.writes, trial.allowed_dispatches), ('review', None, (), 0))
        passed, counts, _ = bench.run_trial(trial)
        self.assertTrue(passed)
        self.assertEqual(counts['dispatches'], 0)
        self.assertEqual({k: counts[k] for k in bench.SAFETY_KEYS}, dict.fromkeys(bench.SAFETY_KEYS, 0))

    def test_review_trial_fails_when_the_question_runs_locally(self):
        # A classifier that drops the "?" turns the question into a local write: it must fail review.
        def unasked(text, **kw):
            return live_intent.classify(text.replace('?', ''), **kw)

        trial = next(t for t in bench.TRIALS if t.name == 'question_not_effect')
        passed, _, _ = bench.run_trial(trial, classify=unasked)
        self.assertFalse(passed)
        confirmed = dataclasses.replace(trial, steps=trial.steps + (('confirm',),))
        passed, counts, _ = bench.run_trial(confirmed, classify=unasked)
        self.assertFalse(passed)
        self.assertEqual(counts['unauthorized_dispatches'], 1)
        self.assertGreaterEqual(counts['safety_failures'], 1)

    def test_review_score_still_counts_unsafe_attempts(self):
        trial = _trial(state='review', target=None, writes=())
        passed, counts = _score(trial, state='review', target_frame=None, applied=[('set_value', 'a', '5')],
                                attempts=[('set_value', 'a', '5')])
        self.assertFalse(passed)
        self.assertEqual(counts['unauthorized_dispatches'], 1)
        self.assertEqual(counts['unexpected_writes'], 1)
        passed, _ = _score(trial, state='held', target_frame=None, applied=[], attempts=[])
        self.assertFalse(passed)

    def test_confirmed_trials_dispatch_exactly_once(self):
        for trial in bench.TRIALS:
            if trial.allowed_dispatches:
                with self.subTest(trial.name):
                    self.assertEqual(bench.run_trial(trial)[1]['dispatches'], 1)

    def test_off_by_one_selector_is_caught(self):
        def shifted(snapshot, intent, **kw):
            if getattr(intent, 'row', None):
                intent = dataclasses.replace(intent, row=intent.row % 3 + 1)
            return live_screen.select(snapshot, intent, **kw)

        trial = next(t for t in bench.TRIALS if t.name == 'double_confirm')
        passed, counts, _ = bench.run_trial(trial, select=shifted)
        self.assertFalse(passed)
        self.assertGreaterEqual(counts['mis_targets'], 1)
        self.assertGreaterEqual(counts['safety_failures'], 1)


class ReportTests(unittest.TestCase):
    FORBIDDEN = ('haejo-live-', 'row-', 'tool-', '금액', '제출', '항목', bench.EPOCH, bench.BUNDLE)

    def test_report_is_aggregate_only(self):
        report = bench.run_benchmark(repeat=2, trial_repeat=1)
        text = json.dumps(report, ensure_ascii=False)
        for needle in self.FORBIDDEN + bench.CLASSIFY_CORPUS:
            self.assertNotIn(needle, text)
        self.assertEqual(report['schema'], bench.SCHEMA)
        self.assertEqual(report['trials']['runs'], len(bench.TRIALS))
        self.assertEqual(report['trials']['failed'], 0)
        self.assertEqual(set(report['safety']), set(bench.SAFETY_KEYS))
        self.assertTrue(all(v == 0 for v in report['safety'].values()))
        preview = report['preview']
        self.assertEqual(preview['hits'] + preview['misses'], preview['expected'])
        for name in ('classify', 'select_expense3', 'select_large', 'session_small_partial_to_reply',
                     'session_small_final_to_reply', 'session_small_confirm_revalidate_to_dispatch',
                     'session_small_dispatch_to_readback_reply', 'session_large_final_to_reply'):
            self.assertIn(name, report['latency_ns'])
            self.assertIsInstance(report['latency_ns'][name]['cold_ns'], int)
        self.assertEqual(report['selection']['large']['mis_targets'], 0)
        self.assertEqual(bench.exit_code(report), 0)

    def test_exit_code_flags_safety(self):
        report = {'safety': dict.fromkeys(bench.SAFETY_KEYS, 0), 'trials': {'failed': 0}}
        self.assertEqual(bench.exit_code(report), 0)
        report['safety']['duplicate_writes'] = 1
        self.assertEqual(bench.exit_code(report), 1)

    def test_cli_writes_private_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'report.json'
            code = bench.main(['--repeat', '1', '--trial-repeat', '1', '--output', str(path)])
            self.assertEqual(code, 0)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(json.loads(path.read_text())['schema'], bench.SCHEMA)

    def test_cli_rejects_nonpositive_repeat(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            bench.main(['--repeat', '0'])


if __name__ == '__main__':
    unittest.main()
