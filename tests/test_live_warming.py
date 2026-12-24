"""Haejo Live idle warming: saved-Flow modules load while the speech pipe is quiet.

Before the first final and with no card, LiveChannel.receive may run one
idle step at a time once the pipe has been quiet for IDLE_WARM_SECONDS. These
tests hold the guardrails: input (whole lines, part of a line, EOF) always
wins over a step, the deadline bounds the steps, a drained or failed warmer
is never called again, nothing idles after a final or under a card, and the
Flow store is never listed or read before a Flow phrase.

Pipes are private os.pipe pairs and the subprocess runs run_live with the
test FakeDriver and a temporary HOME and Flow store: no real helper, screen,
accessibility, application, microphone or network.
"""
import json
import os
import select
import subprocess
import sys
import tempfile
import time
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

from haejo import live_runtime as lr

try:
    from tests.test_live_runtime import ARGS, EPOCH, FakeDriver, req
    from tests.test_live_flow import expense_snapshot, flow_json
    from tests.test_live_runtime_flow import NAME, PHRASE
except ImportError:
    from test_live_runtime import ARGS, EPOCH, FakeDriver, req
    from test_live_flow import expense_snapshot, flow_json
    from test_live_runtime_flow import NAME, PHRASE

ROOT = Path(__file__).resolve().parent.parent
IDLE = lr.IDLE_WARM_SECONDS
FLOW_MODULES = {'haejo.live_flow', 'haejo.flow', 'haejo.contract'}
INTENT = 'haejo.live_intent'
AMOUNT = '2번 행 금액을 3000원으로'


def line(message):
    return json.dumps(message, ensure_ascii=False).encode() + b'\n'


class Steps:
    """An idle step that records its calls; ``results`` decides each return."""

    def __init__(self, *results, action=None):
        self.results = list(results)
        self.calls = []
        self.action = action

    def __call__(self):
        self.calls.append(time.monotonic())
        if self.action is not None:
            self.action(len(self.calls))
        return self.results.pop(0) if self.results else False


class ChannelIdle(unittest.TestCase):
    def setUp(self):
        self.r, self.w = os.pipe()
        self.addCleanup(self._close)
        self.channel = lr.LiveChannel(self.r, self.r, EPOCH)

    def _close(self):
        for fd in (self.r, self.w):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def close_writer(self):
        os.close(self.w)
        self.w = None

    def test_quiet_pipe_runs_each_step_once_after_the_quiet_window(self):
        steps = Steps(True, True, False)
        start = time.monotonic()
        self.assertIsNone(self.channel.receive(start + 0.25, idle=steps))
        self.assertEqual(3, len(steps.calls))
        self.assertGreaterEqual(steps.calls[0] - start, IDLE * 0.9)
        self.assertGreaterEqual(time.monotonic() - start, 0.24)

    def test_waiting_line_is_read_without_any_step(self):
        os.write(self.w, line(req('final', '제출 버튼 찾아줘')))
        steps = Steps(True)
        self.assertEqual('final', self.channel.receive(time.monotonic() + 2, idle=steps)['type'])
        self.assertEqual([], steps.calls)

    def test_part_of_a_line_blocks_every_step_until_the_line_completes(self):
        whole = line(req('partial', '2번 행 금액'))
        os.write(self.w, whole[:10])
        steps = Steps(True, True)
        self.assertIsNone(self.channel.receive(time.monotonic() + 0.15, idle=steps))
        self.assertEqual([], steps.calls)
        os.write(self.w, whole[10:])
        self.assertEqual('partial', self.channel.receive(time.monotonic() + 2, idle=steps)['type'])
        self.assertEqual([], steps.calls)

    def test_part_of_a_line_then_eof_is_truncated_without_a_step(self):
        os.write(self.w, line(req('final', 'x'))[:5])
        self.close_writer()
        steps = Steps(True)
        with self.assertRaises(lr.ChannelInvalid) as caught:
            self.channel.receive(time.monotonic() + 2, idle=steps)
        self.assertEqual('request_truncated', caught.exception.reason)
        self.assertEqual([], steps.calls)

    def test_eof_never_idles(self):
        self.close_writer()
        steps = Steps(True)
        with self.assertRaises(lr.ChannelClosed):
            self.channel.receive(time.monotonic() + 2, idle=steps)
        self.assertEqual([], steps.calls)

    def test_eof_during_warming_stops_the_steps(self):
        steps = Steps(True, True, True, action=lambda n: n == 1 and self.close_writer())
        with self.assertRaises(lr.ChannelClosed):
            self.channel.receive(time.monotonic() + 2, idle=steps)
        self.assertEqual(1, len(steps.calls))

    def test_line_arriving_during_a_step_is_read_before_the_next_step(self):
        steps = Steps(True, True, True, action=lambda n: os.write(self.w, line(req('final', '찾아줘'))))
        message = self.channel.receive(time.monotonic() + 2, idle=steps)
        self.assertEqual('final', message['type'])
        self.assertEqual(1, len(steps.calls))

    def test_no_step_when_the_deadline_is_closer_than_the_quiet_window(self):
        steps = Steps(True)
        real = select.select
        waits = []

        def counted(r, w, x, timeout):
            waits.append(timeout)
            return real(r, w, x, timeout)
        with mock.patch.object(lr._select, 'select', counted):
            self.assertIsNone(self.channel.receive(time.monotonic() + IDLE * 0.6, idle=steps))
        self.assertEqual([], steps.calls)
        # Never a wait past the deadline for the sake of a quiet window.
        self.assertTrue(waits and all(t <= IDLE * 0.6 for t in waits), waits)

    def test_deadline_ends_warming_between_steps(self):
        now = [0.0]

        def advance(_n):
            now[0] += 0.6
        steps = Steps(True, True, True, True, action=advance)
        self.assertIsNone(self.channel.receive(1.0, clock=lambda: now[0], idle=steps))
        self.assertEqual(2, len(steps.calls))     # the clock passed the deadline after two

    def test_drained_warmer_is_not_called_again_and_does_not_spin(self):
        steps = Steps(False)
        real = select.select
        waits = []

        def counted(r, w, x, timeout):
            waits.append(timeout)
            return real(r, w, x, timeout)
        with mock.patch.object(lr._select, 'select', counted):
            self.assertIsNone(self.channel.receive(time.monotonic() + 0.3, idle=steps))
        self.assertEqual(1, len(steps.calls))
        # One quiet window, one poll before the step, then ordinary waits only.
        self.assertLessEqual(len(waits), 6, waits)
        self.assertEqual(IDLE, waits[0])
        self.assertTrue(all(t > IDLE for t in waits[2:-1]), waits)

    def test_without_idle_the_wait_is_unchanged(self):
        real = select.select
        waits = []

        def counted(r, w, x, timeout):
            waits.append(timeout)
            return real(r, w, x, timeout)
        with mock.patch.object(lr._select, 'select', counted):
            self.assertIsNone(self.channel.receive(time.monotonic() + 0.1))
        self.assertLessEqual(len(waits), 3, waits)
        self.assertGreater(waits[0], IDLE)


class Warmer(unittest.TestCase):
    def test_modules_exist_and_never_include_the_store(self):
        self.assertFalse({'store', 'storage'} & set(lr._FLOW_WARM))
        self.assertEqual('live_flow', lr._FLOW_WARM[-1])
        for name in lr._FLOW_WARM:
            self.assertIsNotNone(find_spec('haejo.' + name), name)

    def test_the_classifier_warms_first_and_is_the_one_the_session_uses(self):
        self.assertEqual('live_intent', lr._FLOW_WARM[0])
        self.assertEqual(1, lr._FLOW_WARM.count('live_intent'))
        warm = lr._FlowWarmer()
        self.assertTrue(warm())                   # the real first step: haejo.live_intent
        self.assertIn(INTENT, sys.modules)
        s = lr.LiveSession(ARGS, FakeDriver(), ScriptedChannel())
        self.assertIs(sys.modules[INTENT].classify, s._classifier())

    def test_each_module_once_then_done(self):
        seen = []
        warm = lr._FlowWarmer(('a', 'b'), importer=seen.append)
        self.assertTrue(warm())
        self.assertFalse(warm())
        self.assertTrue(warm.done)
        self.assertFalse(warm())
        self.assertEqual(['a', 'b'], seen)

    def test_an_import_failure_ends_warming(self):
        seen = []

        def importer(name):
            seen.append(name)
            if name == 'b':
                raise ImportError(name)
        warm = lr._FlowWarmer(('a', 'b', 'c'), importer=importer)
        self.assertTrue(warm())
        self.assertFalse(warm())
        self.assertTrue(warm.done)
        self.assertFalse(warm())
        self.assertEqual(['a', 'b'], seen)

    def test_empty_warmer_starts_done(self):
        self.assertTrue(lr._FlowWarmer(()).done)


class ScriptedChannel:
    """Records whether each receive got an idle step, then closes."""

    def __init__(self):
        self.idles = []

    def receive(self, deadline, clock=None, **kwargs):
        self.idles.append(kwargs.get('idle'))
        raise lr.ChannelClosed()

    def send(self, *args, **kwargs):
        return True


class _Card:
    expires = float('inf')


class SessionPassesIdleOnlyBeforeTheFirstFinal(unittest.TestCase):
    def session(self, warm):
        channel = ScriptedChannel()
        return lr.LiveSession(ARGS, FakeDriver(), channel, warm=warm), channel

    def test_fresh_session_offers_the_warmer(self):
        warm = lr._FlowWarmer(('a',), importer=lambda _n: None)
        s, channel = self.session(warm)
        self.assertEqual(('stopped', 'input_closed'), s.run())
        self.assertEqual([warm], channel.idles)

    def test_no_idle_after_a_final_under_a_card_or_once_drained(self):
        for setup in ('final', 'card', 'drained', 'none'):
            warm = lr._FlowWarmer(('a',), importer=lambda _n: None)
            s, channel = self.session(None if setup == 'none' else warm)
            if setup == 'final':
                s.final_seen = True
            elif setup == 'card':
                s.card = _Card()
            elif setup == 'drained':
                warm()
            s.run()
            self.assertEqual([None], channel.idles, setup)

    def test_default_session_never_passes_idle(self):
        s = lr.LiveSession(ARGS, FakeDriver(), ScriptedChannel())
        self.assertIsNone(s._warm)


# run_live as the launcher runs it, reading speech from stdin, with an audit
# hook on the Flow store path and haejo imports. "WARM" on stderr marks the
# start of the haejo.live_flow import so the parent knows warming happened.
CHILD = r'''
import json, os, sys, time
sys.path.insert(0, sys.argv[1])
spec = json.load(open(sys.argv[2], encoding='utf-8'))
store = spec['store']
events = []
def hook(event, args):
    if event in ('open', 'os.listdir', 'os.scandir') and args:
        path = args[0]
        if isinstance(path, bytes):
            path = path.decode('utf-8', 'replace')
        if isinstance(path, str) and path.startswith(store):
            events.append([time.monotonic(), event])
    elif event == 'import' and args and args[0] in ('haejo.live_intent', 'haejo.live_flow', 'haejo.flow',
                                                     'haejo.contract', 'haejo.store'):
        events.append([time.monotonic(), args[0]])
        if args[0] == 'haejo.live_flow':
            os.write(2, b'WARM\n')
from haejo import live_runtime as lr
import haejo.helper
try:
    from tests.test_live_runtime import EPOCH, SAFARI, FakeDriver
except ImportError:
    sys.path.insert(1, os.path.join(sys.argv[1], 'tests'))
    from test_live_runtime import EPOCH, SAFARI, FakeDriver
fake = FakeDriver(spec['items'])
haejo.helper.InheritedHelperDriver = lambda: fake
sys.addaudithook(hook)
code = lr.run_live([SAFARI, '4242', '77'], environ={'HAEJO_LIVE_EPOCH': EPOCH, 'HAEJO_HELPER_FD': '3'},
                   preflight=lambda: {'verdict': 'ready'}, read_fd=0, write_fd=1, platform='darwin',
                   flow_directory=store)
os.write(2, ('AUDIT ' + json.dumps({'code': code, 'events': events, 'calls': fake.names()}) + '\n').encode())
'''


class LauncherWarmsWithoutTouchingTheStore(unittest.TestCase):
    def child(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        store = os.path.join(home.name, 'flows')
        os.mkdir(store, 0o700)
        path = os.path.join(store, NAME + '.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(flow_json(), f, ensure_ascii=False)
        os.chmod(path, 0o600)
        spec = os.path.join(home.name, 'spec.json')
        with open(spec, 'w', encoding='utf-8') as f:
            json.dump({'items': expense_snapshot()['items'], 'store': store}, f, ensure_ascii=False)
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8', 'HOME': home.name, 'TMPDIR': home.name}
        child = subprocess.Popen([sys.executable, '-I', '-B', '-c', CHILD, str(ROOT), spec],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env=env, cwd=home.name)
        self.addCleanup(self.reap, child)
        return child

    @staticmethod
    def reap(child):
        """Kill a child still running, then close every pipe; bounded."""
        if child.poll() is None:
            child.kill()
        try:
            child.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def read_line(self, child, timeout=30):
        """One stdout line, read with select and a deadline (never a blocking readline)."""
        data, end = b'', time.monotonic() + timeout
        while b'\n' not in data:
            remaining = end - time.monotonic()
            if remaining <= 0 or not select.select([child.stdout], [], [], remaining)[0]:
                self.reap(child)
                self.fail(f'no reply within {timeout} s: {data[-400:]!r}')
            chunk = os.read(child.stdout.fileno(), 4096)
            if not chunk:
                self.reap(child)
                self.fail(f'stdout closed before a reply: {data[-400:]!r}')
            data += chunk
        first, _, rest = data.partition(b'\n')
        self.assertEqual(b'', rest, 'one reply expected before the next input')
        return json.loads(first)

    def say(self, child, kind, text):
        child.stdin.write(line(req(kind, text)))
        child.stdin.flush()

    def wait_warm(self, child):
        seen, end = b'', time.monotonic() + 30
        while b'WARM\n' not in seen and time.monotonic() < end and child.poll() is None:
            if select.select([child.stderr], [], [], 0.1)[0]:
                chunk = os.read(child.stderr.fileno(), 4096)
                if not chunk:
                    break
                seen += chunk
        if b'WARM\n' not in seen:
            child.kill()
            out, err = child.communicate(timeout=30)
            self.fail(f'no warming: {(seen + err)[-800:]!r} {out[-400:]!r}')
        return seen

    def finish(self, child, seen):
        child.stdin.close()
        try:
            out, err = child.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            self.reap(child)
            self.fail('child did not end within 30 s after its input closed')
        err = seen + err
        audit = next(l for l in err.decode().splitlines() if l.startswith('AUDIT '))
        return out, json.loads(audit[6:])

    def test_quiet_then_closed_loads_flow_modules_and_never_opens_the_store(self):
        child = self.child()
        seen = self.wait_warm(child)
        out, audit = self.finish(child, seen)
        self.assertEqual(0, audit['code'])
        names = [e[1] for e in audit['events']]
        self.assertLessEqual(FLOW_MODULES | {INTENT}, set(names))
        self.assertEqual(INTENT, names[0], 'the classifier warms first')
        self.assertFalse({'open', 'os.listdir', 'os.scandir', 'haejo.store'} & set(names), audit['events'])
        reply = json.loads(out.decode().splitlines()[-1])
        self.assertEqual(('stopped', 'input_closed'), (reply['state'], reply['reason']))
        self.assertNotIn('act', audit['calls'])

    def test_quiet_then_flow_phrase_reads_the_store_only_after_the_phrase(self):
        child = self.child()
        seen = self.wait_warm(child)
        cut = time.monotonic()
        self.say(child, 'final', PHRASE)
        card = self.read_line(child)
        out, audit = self.finish(child, seen)
        self.assertEqual(('confirm', 'flow', 'awaiting_flow_confirmation'),
                         (card['state'], card.get('kind'), card['reason']), card)
        store = [e for e in audit['events'] if e[1] in ('open', 'os.listdir', 'os.scandir')]
        self.assertTrue(store)
        self.assertTrue(all(t >= cut for t, _ in store), (cut, audit['events']))
        warmed = [t for t, name in audit['events'] if name in FLOW_MODULES | {INTENT}]
        self.assertTrue(warmed and all(t < cut for t in warmed), (cut, audit['events']))
        self.assertNotIn('act', audit['calls'])

    def test_quiet_then_amount_final_classifies_with_the_warmed_module(self):
        child = self.child()
        seen = self.wait_warm(child)
        cut = time.monotonic()
        self.say(child, 'final', AMOUNT)
        card = self.read_line(child)
        out, audit = self.finish(child, seen)
        self.assertEqual(('confirm', 'set_amount', 2, 3000),
                         (card['state'], card.get('kind'), card.get('row'), card.get('amount')), card)
        loads = [t for t, name in audit['events'] if name == INTENT]
        self.assertEqual(1, len(loads), audit['events'])          # loaded once, by the warm-up
        self.assertLess(loads[0], cut)
        self.assertFalse([e for e in audit['events'] if e[1] in ('open', 'os.listdir', 'os.scandir')],
                         audit['events'])                         # an amount never touches the store
        self.assertNotIn('act', audit['calls'])

    def test_partial_first_then_warming_still_loads_the_rest_once(self):
        child = self.child()
        self.say(child, 'partial', AMOUNT)        # arrives before any quiet window
        preview = self.read_line(child)
        self.assertEqual(('preview', 2, 3000), (preview['state'], preview.get('row'), preview.get('amount')),
                         preview)
        seen = self.wait_warm(child)              # warming continues after the partial
        out, audit = self.finish(child, seen)
        self.assertEqual(0, audit['code'])
        names = [e[1] for e in audit['events']]
        self.assertEqual(1, names.count(INTENT), audit['events'])  # the partial loaded it, the step reused it
        self.assertEqual(INTENT, names[0])
        self.assertLessEqual(FLOW_MODULES, set(names))
        self.assertFalse({'open', 'os.listdir', 'os.scandir'} & set(names), audit['events'])
        reply = json.loads(out.decode().splitlines()[-1])
        self.assertEqual(('stopped', 'input_closed'), (reply['state'], reply['reason']))
        self.assertNotIn('act', audit['calls'])


if __name__ == '__main__':
    unittest.main()
