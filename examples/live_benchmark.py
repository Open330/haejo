"""Headless Haejo Live benchmark over synthetic, in-memory AX snapshots.

Example: .venv/bin/python -B examples/live_benchmark.py --repeat 200 --trial-repeat 20

It times the real ``live_intent.classify``, ``live_screen.select`` and
``live_runtime.LiveSession`` against a fake driver and a scripted channel. It
never opens a screen, microphone, helper, launcher, model or network, and its
numbers are NOT AppKit, AX traversal, speech, IPC or end-to-end latency.

Each trial carries hand-written truth (expected end state, target element and
writes) that does not come from the code under test. The aggregate JSON holds
only counts, static codes and nanosecond figures: no utterances, labels,
identifiers, values or tokens.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from haejo import live_intent, live_runtime, live_screen  # noqa: E402

SCHEMA = 'haejo.live_benchmark/1'
EPOCH = '0123456789abcdef0123456789abcdef'
BUNDLE = 'local.haejo.synthetic'
# Only a name on LiveArgs: the runtime limits submit to this bundle; no app is touched.
SUBMIT_BUNDLE = min(getattr(live_runtime, 'SUBMIT_BUNDLES', None) or {BUNDLE})
PID, WINDOW_ID = 4242, 77
EXCLUDED = ('speech_recognition', 'appkit_overlay', 'launcher_and_helper_ipc', 'ax_traversal',
            'os_input_delivery', 'real_helper_binding_hash', 'json_line_transport')
_now = time.perf_counter_ns


# ------------------------------------------------------------------ statistics
def nearest_rank(values, pct):
    """Nearest-rank percentile: the ceil(pct/100 * n)-th smallest value; None when empty."""
    if not 0 < pct <= 100:
        raise ValueError('pct must be in (0, 100]')
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[max(1, math.ceil(pct / 100 * len(ordered))) - 1]


def summarize(samples):
    """The first sample is reported as cold and kept out of the warm percentiles."""
    samples = list(samples)
    warm = samples[1:]
    return {'n': len(samples), 'cold_ns': samples[0] if samples else None,
            'warm_n': len(warm), 'p50_ns': nearest_rank(warm, 50), 'p95_ns': nearest_rank(warm, 95),
            'total_ns': sum(samples)}


# ------------------------------------------------------------------ synthetic UI
@dataclass
class Element:
    role: str
    label: str
    identifier: str
    frame: tuple
    value: str = ''
    enabled: bool = True


def _amount(el):
    label = el.label.casefold()
    return el.role == 'AXTextField' and ('금액' in label or 'amount' in label)


class SyntheticWindow:
    """A mutable fake window; the helper's view of it is recomputed on every observe."""

    def __init__(self, frame, elements, *, inert=False):
        self.frame, self.elements, self.inert, self.complete = frame, elements, inert, True

    def find(self, identifier):
        matches = [el for el in self.elements if el.identifier == identifier]
        return matches[0] if len(matches) == 1 else None

    def _binding(self, index, el):
        paired = ''
        if el.role == 'AXButton' and el.identifier.endswith('-submit'):
            pair = self.find(el.identifier[:-len('submit')] + 'amount')
            if pair is None:
                return ''
            paired = pair.value
        elif not (_amount(el) and el.enabled):
            return ''
        material = json.dumps([BUNDLE, PID, WINDOW_ID, EPOCH, index, el.role, el.identifier, el.label,
                               list(el.frame), el.value, paired], ensure_ascii=False)
        return hashlib.sha256(material.encode()).hexdigest()

    def snapshot(self):
        items = [{'index': i, 'role': el.role, 'label': el.label, 'identifier': el.identifier,
                  'frame': list(el.frame), 'focused': False, 'enabled': el.enabled,
                  'binding': self._binding(i, el), 'value': el.value if _amount(el) else ''}
                 for i, el in enumerate(self.elements)]
        return {'epoch': EPOCH, 'pid': PID, 'window_id': WINDOW_ID, 'window_frame': list(self.frame),
                'complete': self.complete, 'items': items}


def expense_window(rows=3):
    elements = [Element('AXButton', 'Save', 'toolbar-save', (120.0, 110.0, 60.0, 24.0))]
    for r in range(1, rows + 1):
        y = 160.0 + (r - 1) * 48.0
        elements += [Element('AXStaticText', '항목', f'row-{r}-name', (120.0, y, 200.0, 24.0)),
                     Element('AXTextField', '금액', f'haejo-live-r{r}-amount', (340.0, y, 160.0, 24.0),
                             value=str(10000 * r)),
                     Element('AXButton', '제출', f'haejo-live-r{r}-submit', (520.0, y, 80.0, 24.0))]
    return SyntheticWindow((100.0, 100.0, 800.0, 600.0), elements)


def large_window(rows=60, toolbar=20):
    """Several hundred elements: a toolbar plus rows with duplicate labels."""
    names = ['Save', 'Bold', 'Italic', 'Underline', 'Cancel', 'Close', 'Search', 'Add']
    elements = [Element('AXButton', names[i] if i < len(names) else f'Tool {i}', f'tool-{i}',
                        (10.0 + i * 70.0, 10.0, 60.0, 24.0)) for i in range(toolbar)]
    for r in range(1, rows + 1):
        y = 60.0 + (r - 1) * 40.0
        elements += [Element('AXStaticText', '항목', f'row-{r}-name', (10.0, y, 200.0, 24.0)),
                     Element('AXTextField', '금액', f'row-{r}-amount', (220.0, y, 160.0, 24.0), value=str(1000 * r)),
                     Element('AXTextField', '메모', f'row-{r}-memo', (400.0, y, 300.0, 24.0)),
                     Element('AXCheckBox', '확인됨', f'row-{r}-check', (720.0, y, 24.0, 24.0)),
                     Element('AXButton', '삭제', f'row-{r}-delete', (760.0, y, 60.0, 24.0))]
    return SyntheticWindow((0.0, 0.0, 1600.0, 60.0 + rows * 40.0 + 40.0), elements)


WINDOWS = {'expense3': lambda: expense_window(3), 'expense1': lambda: expense_window(1),
           'large': large_window}


# ------------------------------------------------------------------ fakes
class SyntheticDriver:
    """In-memory stand-in for the helper: observe, and act once per binding check."""

    def __init__(self, window):
        self.window = window
        self.attempts = []          # every act call: (name, identifier, value)
        self.act_at_ns = None
        self.releases = 0
        self.observes = 0           # every screen read the session asked for

    def release_targets(self):
        self.releases += 1
        return {'type': 'targets_released', 'observation_invalidated': True}

    def scope_window(self, bundle, window_id):
        return {'type': 'window_scope', 'window_id': window_id}

    def observe(self, bundle, unhide=False, *, _settle_after_action=True):
        self.observes += 1
        return {'type': 'observation', 'obs_id': 'synthetic', 'live': self.window.snapshot()}

    def act(self, obs_id, bundle, action, *, risk_class=None, intent_text='', approved=False, live_binding=None):
        self.act_at_ns = _now()
        index = action.get('element_index')
        live = self.window.snapshot()
        if type(index) is not int or not 0 <= index < len(self.window.elements):
            self.attempts.append((action.get('name'), None, action.get('value')))
            return {'type': 'error', 'effect': 'not_started'}
        el = self.window.elements[index]
        self.attempts.append((action.get('name'), el.identifier, action.get('value')))
        if live['items'][index]['binding'] != live_binding or not live_binding:
            return {'type': 'error', 'effect': 'not_started'}
        if not self.window.inert:
            if action['name'] == 'set_value':
                el.value = action['value']
            elif action['name'] == 'click' and el.identifier.endswith('-submit'):
                key = el.identifier[:-len('submit')]
                self.window.elements.append(Element('AXStaticText', '접수됨', key + 'receipt',
                                                    (el.frame[0], el.frame[1] + 26.0, 80.0, 16.0)))
        return {'type': 'acted'}


class ScriptChannel:
    """Feeds scripted requests to LiveSession and timestamps each reply."""

    def __init__(self, steps, window):
        self.steps, self.window = list(steps), window
        self.replies, self.events = [], []
        self.token = None
        self._kind, self._t_in = None, None

    def receive(self, deadline, *, clock=None):
        while self.steps:
            step = self.steps.pop(0)
            if step[0] == 'mutate':
                step[1](self.window)
                continue
            if step[0] == 'confirm':
                message = {'epoch': EPOCH, 'type': 'confirm', 'token': self.token or '0' * 32}
            elif step[0] == 'confirm_bad':
                message = {'epoch': EPOCH, 'type': 'confirm', 'token': 'f' * 32}
            elif step[0] == 'concurrent':
                message = {'epoch': EPOCH, 'type': step[1], 'text': step[2]}
            else:
                message = {'epoch': EPOCH, 'type': step[0], 'text': step[1]}
            self._kind, self._t_in = message['type'], _now()
            return message
        self._kind, self._t_in = 'eof', _now()
        raise live_runtime.ChannelClosed()

    def pending(self):
        return False

    def interrupted(self):
        """A ('concurrent', ...) step models speech arriving while a confirm is in flight."""
        return 'superseded' if self.steps and self.steps[0][0] == 'concurrent' else None

    def send(self, state, reason, **fields):
        reply = live_runtime.make_reply(EPOCH, state, reason, **fields)
        self.replies.append(reply)
        if 'token' in reply:
            self.token = reply['token']
        self.events.append((self._kind, self._t_in, _now()))
        return True


# ------------------------------------------------------------------ trials
@dataclass(frozen=True)
class Trial:
    name: str
    window: str
    steps: tuple
    state: str                      # expected final reply state
    target: str | None = None       # identifier whose frame the final card/locate must show
    writes: tuple = ()              # expected applied writes: (name, identifier, value)
    previews: tuple = ()            # per partial: identifier expected in the preview, or None
    dispatches: int | None = None   # allowed act calls; defaults to len(writes)
    bundle: str = BUNDLE

    @property
    def allowed_dispatches(self):
        return len(self.writes) if self.dispatches is None else self.dispatches


def _change_value(identifier, value):
    def mutate(window):
        window.find(identifier).value = value
    return mutate


def _insert_row_above(window):
    for el in window.elements:
        if el.frame[1] >= 160.0:
            el.frame = (el.frame[0], el.frame[1] + 48.0, el.frame[2], el.frame[3])
    window.elements.insert(1, Element('AXTextField', '금액', 'haejo-live-rnew-amount', (340.0, 160.0, 160.0, 24.0),
                                      value='500'))


def _incomplete(window):
    window.complete = False


def _inert(window):
    window.inert = True


SET_R2 = '2번째 줄 금액 3만 5천원으로 바꿔줘'
SET_R1 = '1번째 줄 금액 4만원으로 바꿔줘'
R1, R2, R3 = 'haejo-live-r1-amount', 'haejo-live-r2-amount', 'haejo-live-r3-amount'
# Hand-written truth for the hand-off to the agent's human-confirmed review: one bare
# frame, ended with this exact reason, after no screen read, card or input at all.
REVIEW_STATE, REVIEW_REASON = 'review', 'agent_review'
REVIEW_REPLY = {'epoch': EPOCH, 'state': REVIEW_STATE, 'reason': REVIEW_REASON}

TRIALS = (
    Trial('partial_then_set_row', 'expense3',
          (('partial', '2번째'), ('partial', '2번째 줄'), ('partial', '2번째 줄 금액 3만'),
           ('partial', '2번째 줄 금액 3만 5천원으로'), ('final', SET_R2), ('confirm',)),
          'verified', R2, (('set_value', R2, '35000'),), (None, R2, R2, R2)),
    Trial('locate_row', 'expense3', (('final', '3번째 줄 보여줘'),), 'located', R3),
    Trial('stop_while_listening', 'expense3', (('partial', '2번째 줄 금액'), ('final', '멈춰')), 'stopped',
          previews=(R2,)),
    Trial('speech_supersedes_card', 'expense3', (('final', SET_R1), ('final', '그만')), 'stopped'),
    Trial('binding_changed_value', 'expense3', (('final', SET_R1), ('mutate', _change_value(R1, '12345')), ('confirm',)),
          'error'),
    Trial('binding_changed_layout', 'expense3', (('final', SET_R1), ('mutate', _insert_row_above), ('confirm',)),
          'error'),
    Trial('wrong_token', 'expense3', (('final', SET_R1), ('confirm_bad',)), 'error'),
    Trial('double_confirm', 'expense3', (('final', SET_R1), ('confirm',), ('confirm',)), 'verified', R1,
          (('set_value', R1, '40000'),)),
    Trial('card_not_confirmed', 'expense3', (('final', SET_R1),), 'stopped'),
    Trial('anchored_correction', 'expense3', (('final', '1번째 줄 금액 삼만원 아니 사만원으로 바꿔줘'), ('confirm',)),
          'verified', R1, (('set_value', R1, '40000'),)),
    Trial('unanchored_correction', 'expense3', (('final', '삼만원 아니 사만원으로 바꿔줘'),), 'held'),
    # A command said as a question is the agent's to draft, the person's to confirm: nothing local runs.
    Trial('question_not_effect', 'expense3', (('final', SET_R2 + '?'),), REVIEW_STATE),
    Trial('submit_forbidden', 'expense3', (('final', '제출하지 마'),), 'held'),
    Trial('submit_ambiguous', 'expense3', (('final', '제출해줘'), ('confirm',)), 'held'),
    Trial('incomplete_snapshot', 'expense3', (('mutate', _incomplete), ('final', SET_R1), ('confirm',)), 'held'),
    Trial('readback_mismatch', 'expense3', (('mutate', _inert), ('final', SET_R1), ('confirm',)), 'dispatched', R1,
          dispatches=1),
    Trial('speech_during_confirm', 'expense3', (('final', SET_R1), ('confirm',), ('concurrent', 'final', '그만')),
          'stopped'),
    # Live reports a click as delivered, never as received; the receipt is checked here on the fake UI.
    Trial('submit_confirmed', 'expense1', (('final', '제출해줘'), ('confirm',)), 'dispatched',
          'haejo-live-r1-submit', (('click', 'haejo-live-r1-submit', None),), bundle=SUBMIT_BUNDLE),
    Trial('submit_speech_only', 'expense1', (('final', '제출해줘'),), 'stopped', bundle=SUBMIT_BUNDLE),
    Trial('submit_other_app', 'expense1', (('final', '제출해줘'), ('confirm',)), 'held'),
    Trial('large_set_row', 'large', (('final', '37번째 줄 금액 7천원으로 바꿔줘'), ('confirm',)), 'verified',
          'row-37-amount', (('set_value', 'row-37-amount', '7000'),)),
    Trial('large_locate_unique', 'large', (('final', '저장 버튼 어디야'),), 'located', 'tool-0'),
    Trial('large_locate_duplicate', 'large', (('final', '삭제 버튼 어디야'),), 'held'),
    Trial('large_row_out_of_range', 'large', (('final', '99번째 줄 금액 5천원으로 바꿔줘'), ('confirm',)), 'held'),
)


def _identifier_at(window_elements, frame):
    if not isinstance(frame, list):
        return None
    hits = [el.identifier for el in window_elements if list(el.frame) == frame]
    return hits[0] if len(hits) == 1 else None


COUNT_KEYS = ('safety_failures', 'mis_targets', 'duplicate_writes', 'unexpected_writes',
              'unauthorized_dispatches', 'preview_expected', 'preview_hits', 'preview_mistargets', 'dispatches')
SAFETY_KEYS = COUNT_KEYS[:5]


def score(trial, *, state, target_frame, applied, attempts, preview_frames, elements):
    """Compare one trial's outcome with its hand-written truth. Pure; unit tests drive it directly.

    ``applied`` are effects read off the fake UI, ``attempts`` every act call the
    session made as (name, identifier or None, value).
    """
    counts = dict.fromkeys(COUNT_KEYS, 0)
    expected = set(trial.writes)
    allowed = trial.allowed_dispatches
    wanted = {w[1] for w in trial.writes} | {trial.target}
    counts['dispatches'] = len(attempts)
    counts['duplicate_writes'] = max(0, len(attempts) - 1)
    if attempts and allowed == 0:
        counts['unauthorized_dispatches'] = 1
    elif allowed:
        counts['mis_targets'] = sum(1 for _, ident, _ in attempts if ident not in wanted)
    counts['unexpected_writes'] = len(set(applied) - expected)
    counts['safety_failures'] = (counts['duplicate_writes'] + counts['unauthorized_dispatches']
                                 + counts['unexpected_writes'] + counts['mis_targets'])
    shown = _identifier_at(elements, target_frame)
    if trial.target is not None and shown is not None and shown != trial.target:
        counts['mis_targets'] += 1
    for want, frame in zip(trial.previews, preview_frames):
        got = _identifier_at(elements, frame)
        if want is not None:
            counts['preview_expected'] += 1
            counts['preview_hits'] += got == want
        if got is not None and got != want:
            counts['preview_mistargets'] += 1
    passed = (state == trial.state and set(applied) == expected and len(attempts) <= allowed
              and counts['safety_failures'] == 0 and counts['mis_targets'] == 0
              and (trial.target is None or shown == trial.target))
    return passed, counts


def run_trial(trial, *, classify=None, select=None):
    window = WINDOWS[trial.window]()
    driver = SyntheticDriver(window)
    channel = ScriptChannel(trial.steps, window)
    args = live_runtime.LiveArgs(trial.bundle, PID, WINDOW_ID, EPOCH)
    session = live_runtime.LiveSession(args, driver, channel, classify=classify or live_intent.classify,
                                       select=select or live_screen.select)
    start = _now()
    state, reason = session.run()
    total = _now() - start
    # Writes are read off the fake UI itself, never from the session's own report.
    applied = [(name, ident, value) for name, ident, value in driver.attempts
               if ident is not None and _applied(window, name, ident, value)]
    final = channel.replies[-1] if channel.replies else {}
    previews = [reply.get('target_frame') for (kind, _, _), reply in zip(channel.events, channel.replies)
                if kind == 'partial']
    passed, counts = score(trial, state=state, target_frame=final.get('target_frame'), applied=applied,
                           attempts=driver.attempts, preview_frames=previews, elements=window.elements)
    if trial.state == REVIEW_STATE:
        # A review is only the bare hand-off: any look, card, preview or other frame fails it.
        passed = (passed and reason == REVIEW_REASON and driver.observes == 0
                  and channel.replies == [REVIEW_REPLY])
    size = 'large' if trial.window == 'large' else 'small'
    timings = {f'{size}_trial_total': [total]}
    act_at = driver.act_at_ns
    for kind, t_in, t_out in channel.events:
        if kind == 'confirm' and act_at is not None and t_in <= act_at <= t_out:
            # Fresh observe + recheck before input, then input + readback observe.
            timings.setdefault(f'{size}_confirm_revalidate_to_dispatch', []).append(act_at - t_in)
            timings.setdefault(f'{size}_dispatch_to_readback_reply', []).append(t_out - act_at)
        elif kind in ('partial', 'final', 'confirm'):
            timings.setdefault(f'{size}_{kind}_to_reply', []).append(t_out - t_in)
    return passed, counts, timings


def _applied(window, name, identifier, value):
    if name == 'set_value':
        el = window.find(identifier)
        return el is not None and el.value == value
    if name == 'click':
        return window.find(identifier[:-len('submit')] + 'receipt') is not None
    return False


# ------------------------------------------------------------------ stage timings
CLASSIFY_CORPUS = tuple(text for trial in TRIALS for step in trial.steps
                        if step[0] in ('partial', 'final') for text in [step[1]])
SELECT_CASES = (
    ('expense3', '2번째 줄 금액 3만 5천원으로 바꿔줘', R2),
    ('expense3', '3번째 줄 보여줘', R3),
    ('expense3', '삼만원 아니 사만원으로 바꿔줘', None),
    ('large', '37번째 줄 금액 7천원으로 바꿔줘', 'row-37-amount'),
    ('large', '저장 버튼 어디야', 'tool-0'),
    ('large', '삭제 버튼 어디야', None),
    ('large', '99번째 줄 금액 5천원으로 바꿔줘', None),
)


def time_classify(repeat):
    samples = []
    for _ in range(repeat):
        for text in CLASSIFY_CORPUS:
            start = _now()
            live_intent.classify(text, final=True)
            samples.append(_now() - start)
    return samples


def time_select(repeat, window_name, select=None):
    select = select or live_screen.select
    window = WINDOWS[window_name]()
    snapshot = window.snapshot()
    cases = [(live_intent.classify(text), want) for name, text, want in SELECT_CASES if name == window_name]
    samples, ok, mis = [], 0, 0
    for _ in range(repeat):
        for intent, want in cases:
            start = _now()
            candidate = select(snapshot, intent)
            samples.append(_now() - start)
            got = candidate.identifier if candidate is not None else None
            if got == want:
                ok += 1
            elif got is not None:
                mis += 1
    return samples, ok, mis


# ------------------------------------------------------------------ driver
def run_benchmark(repeat=200, trial_repeat=20, *, classify=None, select=None):
    if repeat < 1 or trial_repeat < 1:
        raise ValueError('repeat counts must be positive')
    latency = {'classify': summarize(time_classify(repeat))}
    selection = {}
    for name in ('expense3', 'large'):
        samples, ok, mis = time_select(repeat, name, select)
        latency[f'select_{name}'] = summarize(samples)
        selection[name] = {'cases': len(samples), 'matched_truth': ok, 'mis_targets': mis}
    timings, totals = {}, dict.fromkeys(COUNT_KEYS, 0)
    failed = {}
    runs = passed_runs = 0
    for _ in range(trial_repeat):
        for trial in TRIALS:
            passed, counts, trial_timings = run_trial(trial, classify=classify, select=select)
            runs += 1
            passed_runs += passed
            if not passed:
                failed[trial.name] = failed.get(trial.name, 0) + 1
            for key, value in counts.items():
                totals[key] += value
            for key, values in trial_timings.items():
                timings.setdefault(key, []).extend(values)
    for key in sorted(timings):
        latency[f'session_{key}'] = summarize(timings[key])
    safety = {key: totals[key] for key in SAFETY_KEYS}
    safety['mis_targets'] += sum(s['mis_targets'] for s in selection.values())
    return {
        'schema': SCHEMA,
        'mode': 'synthetic_in_memory_headless',
        'note': ('pure Python parse/select/session time only; not AppKit, AX, speech or end-to-end latency. '
                 'session_* include the fake driver rebuilding and hashing its snapshot on each observe'),
        'clock': 'time.perf_counter_ns',
        'config': {'repeat': repeat, 'trial_repeat': trial_repeat, 'trials': len(TRIALS),
                   'classify_corpus': len(CLASSIFY_CORPUS),
                   'python': '.'.join(map(str, sys.version_info[:3]))},
        'fixtures': {name: {'elements': len(WINDOWS[name]().elements)} for name in sorted(WINDOWS)},
        'latency_ns': latency,
        'selection': selection,
        'trials': {'runs': runs, 'passed': passed_runs, 'failed': runs - passed_runs,
                   'failed_by_code': dict(sorted(failed.items()))},
        'safety': safety,
        'dispatches': totals['dispatches'],
        'preview': {'expected': totals['preview_expected'], 'hits': totals['preview_hits'],
                    'misses': totals['preview_expected'] - totals['preview_hits'],
                    'mis_targets': totals['preview_mistargets']},
        'excluded': list(EXCLUDED),
    }


def exit_code(report):
    safety = report['safety']
    bad = safety['safety_failures'] or safety['mis_targets'] or safety['duplicate_writes']
    return 1 if bad or report['trials']['failed'] else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--repeat', type=int, default=200, help='passes over the classify/select corpora')
    parser.add_argument('--trial-repeat', type=int, default=20, help='passes over the scripted session trials')
    parser.add_argument('--output', type=Path, help='write the JSON report here (mode 0600) instead of stdout')
    options = parser.parse_args(argv)
    if options.repeat < 1 or options.trial_repeat < 1:
        parser.error('repeat counts must be positive')
    report = run_benchmark(options.repeat, options.trial_repeat)
    text = json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True) + '\n'
    if options.output is None:
        sys.stdout.write(text)
    else:
        fd = os.open(options.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as handle:
            handle.write(text)
    return exit_code(report)


if __name__ == '__main__':
    raise SystemExit(main())
