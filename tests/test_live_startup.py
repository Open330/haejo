"""Haejo Live startup: the launcher's `-m haejo.cli live` path stays light and equivalent.

The launcher runs `python -I -B -m haejo.cli live <bundle> <pid> <window>`.
That path must reach live_runtime.cli_main exactly as main() does, get its
driver from the same factory every command uses, and never load the agent
and Flow-authoring layers that only ordinary commands need. Ordinary imports
of haejo.cli keep every name and patch point.

Children run with a temporary HOME, only the session-lock preflight verdict
injected, and the test-only SimulatedHelper on the inherited socket: no real
helper, screen, accessibility, application, microphone or network.
"""
import ast
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import haejo
import haejo._driver_factory as factory
import haejo.agent
import haejo.cli as cli
from haejo import live_runtime as lr
from haejo.helper import HelperUnavailable

try:
    from tests.fixtures.live_test_transport import BUNDLE, PID, WINDOW, ExpenseScene, SimulatedHelper
except ImportError:
    from fixtures.live_test_transport import BUNDLE, PID, WINDOW, ExpenseScene, SimulatedHelper

ROOT = Path(__file__).resolve().parent.parent

# As `-m haejo.cli` runs the module (runpy, run_name='__main__'), from this
# checkout, with only the preflight verdict injected.
SHIM = r'''
import runpy, sys
sys.path.insert(0, sys.argv[1])
import haejo.session
haejo.session.preflight = lambda: {'verdict': 'ready'}
sys.argv = ['haejo-cli'] + sys.argv[2:]
runpy.run_module('haejo.cli', run_name='__main__', alter_sys=True)
'''


class Child:
    """One isolated `-m haejo.cli` child under -X importtime."""

    def __init__(self, test):
        home = tempfile.TemporaryDirectory()
        test.addCleanup(home.cleanup)
        self.home = home.name

    def run(self, argv, *, helper=None, epoch=None, shim=True, stdin=subprocess.DEVNULL):
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8', 'HOME': self.home, 'TMPDIR': self.home}
        fds = ()
        if helper is not None:
            env.update(HAEJO_LIVE_EPOCH=epoch, HAEJO_HELPER_FD=str(helper.fd))
            fds = (helper.fd,)
        head = [sys.executable, '-I', '-B', '-X', 'importtime']
        command = head + (['-c', SHIM, str(ROOT)] if shim else ['-c', _M_SHIM, str(ROOT)]) + list(argv)
        done = subprocess.run(command, stdin=stdin, capture_output=True, env=env, cwd=self.home,
                              pass_fds=fds, timeout=60)
        imported = {line.rsplit('|', 1)[-1].strip() for line in done.stderr.decode().splitlines()
                    if line.startswith('import time:') and 'cumulative' not in line}
        return done, imported


# The ordinary `-m haejo.cli` start for any command, no injection at all.
_M_SHIM = r'''
import runpy, sys
sys.path.insert(0, sys.argv[1])
sys.argv = ['haejo-cli'] + sys.argv[2:]
runpy.run_module('haejo.cli', run_name='__main__', alter_sys=True)
'''


class OrdinaryImportKeepsNames(unittest.TestCase):
    def test_cli_reexports_the_one_driver_factory(self):
        self.assertIs(cli._make_driver, factory._make_driver)
        self.assertIs(cli._with_journal, factory._with_journal)
        self.assertIs(cli._execution_journal, factory._execution_journal)
        self.assertIs(cli._JournalUnavailable, factory._JournalUnavailable)
        self.assertIs(cli.Agent, haejo.agent.Agent)
        self.assertIsNone(cli._execution_journal.get())

    def test_cli_defines_no_second_factory_and_a_patch_restores_it(self):
        # cli's commands look the name up in cli's own globals, as before; the
        # call sites themselves are exercised by the tests that patch it.
        tree = ast.parse(Path(cli.__file__).read_text(encoding='utf-8'))
        defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        self.assertFalse({'_make_driver', '_with_journal', '_JournalUnavailable'} & defined)
        sentinel = object()
        with mock.patch.object(cli, '_make_driver', return_value=sentinel) as made:
            self.assertIs(sentinel, cli._make_driver(['--helper']))
        made.assert_called_once_with(['--helper'])
        self.assertIs(cli._make_driver, factory._make_driver)

    def test_helper_flag_still_fails_closed_without_the_launcher_socket(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('HAEJO_HELPER_FD', None)
            haejo.helper.InheritedHelperDriver._shared = None
            with self.assertRaises(HelperUnavailable):
                factory._make_driver(['--helper'])
            haejo.helper.InheritedHelperDriver._shared = None


class OneLiveDispatch(unittest.TestCase):
    def test_only_the_exact_first_word_is_live(self):
        with mock.patch.object(lr, 'cli_main', return_value=7) as live:
            self.assertEqual(7, cli._live(['live', BUNDLE, '1', '2']))
            live.assert_called_once_with([BUNDLE, '1', '2'])
            for other in ([], ['Live'], ['--task', 'new', 'live'], ['--help', 'live'], ['run', 'live']):
                self.assertIsNone(cli._live(other), other)
            self.assertEqual(1, live.call_count)

    def test_main_takes_the_same_branch_with_no_task_binding(self):
        with mock.patch.object(lr, 'cli_main', return_value=0) as live, \
                mock.patch.object(cli, '_task_binding', side_effect=AssertionError('bound')):
            self.assertEqual(0, cli.main(['live', BUNDLE, str(PID), str(WINDOW)]))
        live.assert_called_once_with([BUNDLE, str(PID), str(WINDOW)])

    def test_script_start_sets_streams_then_uses_main_branch_before_heavy_imports(self):
        tree = ast.parse(Path(cli.__file__).read_text(encoding='utf-8'))
        body = tree.body
        guard = next(i for i, n in enumerate(body) if isinstance(n, ast.If)
                     and ast.unparse(n.test) == "__name__ == '__main__'")
        agent = next(i for i, n in enumerate(body) if isinstance(n, ast.ImportFrom) and n.module == 'agent')
        self.assertLess(guard, agent)
        calls = [ast.unparse(c.func) for c in ast.walk(body[guard]) if isinstance(c, ast.Call)]
        self.assertEqual(['_utf8_streams', '_live', 'sys.exit'], calls)
        # main() and the script start are the only callers of _live.
        callers = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                   and any(isinstance(c, ast.Call) and ast.unparse(c.func) == '_live' for c in ast.walk(n))}
        self.assertEqual({'main'}, callers)
        # The namespace conflict check still runs before anything else.
        first = next(i for i, n in enumerate(body) if isinstance(n, ast.If))
        self.assertIn('__haejo_runtime__', ast.unparse(body[first]))
        self.assertLess(first, guard)

    def test_default_live_driver_is_the_factory_function(self):
        calls = []

        def refuse(argv):
            calls.append(argv)
            raise HelperUnavailable('test')
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        os.close(in_w)
        epoch = secrets.token_hex(16)
        try:
            with mock.patch.object(factory, '_make_driver', refuse):
                code = lr.run_live([BUNDLE, str(PID), str(WINDOW)], environ={
                    'HAEJO_LIVE_EPOCH': epoch, 'HAEJO_HELPER_FD': '3'},
                    preflight=lambda: {'verdict': 'ready'}, read_fd=in_r, write_fd=out_w, platform='darwin')
            os.close(out_w)
            out_w = None
            with os.fdopen(out_r, 'rb') as f:
                out_r = None
                reply = json.loads(f.read().decode().splitlines()[-1])
        finally:
            for fd in (in_r, out_r, out_w):
                if fd is not None:
                    os.close(fd)
        self.assertEqual(2, code)
        self.assertEqual([['--helper']], calls)
        self.assertEqual(('error', 'helper_unavailable'), (reply.get('state'), reply.get('reason')))


class LauncherPathStaysLight(unittest.TestCase):
    HEAVY = {'haejo.cli', 'haejo.agent', 'haejo.task', 'haejo.document_scope'}
    # Saved-Flow modules load only when a Flow is actually requested.
    FLOW = {'haejo.store', 'haejo.flow', 'haejo.contract', 'haejo.live_flow'}
    # The policy check every card runs is loaded before speech.
    FINAL = {'haejo.safety'}

    def test_live_start_loads_no_agent_and_ends_like_main(self):
        child = Child(self)
        epoch = secrets.token_hex(16)
        helper = SimulatedHelper(ExpenseScene(), epoch).start()
        try:
            done, imported = child.run(['live', BUNDLE, str(PID), str(WINDOW)], helper=helper, epoch=epoch)
        finally:
            helper.close()
        self.assertEqual(0, done.returncode, done.stderr.decode()[-400:])
        lines = done.stdout.decode().splitlines()
        self.assertEqual(1, len(lines))
        self.assertEqual({'epoch': epoch, 'state': 'stopped', 'reason': 'input_closed'}, json.loads(lines[0]))
        self.assertEqual(['ping', 'release_targets'], [f.get('type') for f in helper.frames])
        self.assertEqual([], helper.violations)
        self.assertEqual(set(), (self.HEAVY | self.FLOW) & imported)
        self.assertLessEqual(self.FINAL | {'haejo._driver_factory', 'haejo.live_runtime', 'haejo.helper',
                                           'haejo.access_log', 'haejo.session'}, imported)
        logs = Path(child.home, 'Library', 'Application Support', 'Haejo', 'Logs')
        self.assertTrue(sys.platform != 'darwin' or any(logs.rglob('*')), 'live access log kept')

    def test_refused_live_start_stays_silent_and_light(self):
        done, imported = Child(self).run(['live', BUNDLE, str(PID), str(WINDOW)], shim=False)
        self.assertEqual((2, b''), (done.returncode, done.stdout))
        self.assertEqual(set(), self.HEAVY & imported)
        self.assertNotIn('haejo.session', imported)     # refused before preflight

    def test_other_commands_still_run_the_whole_cli(self):
        for argv in (['--version'], ['live-ish'], ['Live']):
            done, imported = Child(self).run(argv, shim=False)
            self.assertIn('haejo.agent', imported, argv)
            if argv == ['--version']:
                self.assertEqual(0, done.returncode)
                self.assertEqual(cli.version_text().strip(), done.stdout.decode().strip())
            else:
                self.assertEqual(2, done.returncode, argv)
                self.assertTrue(done.stdout.decode().startswith('unknown command'), argv)


# run_live as cli_main runs it (own access log, current log set, the real
# driver factory), in a fresh interpreter so module loading is observable.
# Only the helper class behind --helper is the test FakeDriver.
SESSION = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
spec = json.load(open(sys.argv[2], encoding='utf-8'))
from haejo import live_runtime as lr
from haejo.access_log import AccessLog, current
import haejo.helper
try:
    from tests.test_live_runtime import EPOCH, SAFARI, FakeDriver, Pipes, req
except ImportError:
    sys.path.insert(1, os.path.join(sys.argv[1], 'tests'))
    from test_live_runtime import EPOCH, SAFARI, FakeDriver, Pipes, req
watched = spec['watched']
before = sorted(m for m in watched if m in sys.modules)
fake = FakeDriver(spec['items'])
def apply(driver, action):
    hit = next(i for i in driver.items if i['index'] == action['element_index'])
    hit['value'] = action['value']
fake.after_act = apply
haejo.helper.InheritedHelperDriver = lambda: fake
pipes = Pipes()
pipes.write(req('final', spec['text']))
log = AccessLog('live')
token = current.set(log)
try:
    code = lr.run_live([SAFARI, '4242', '77'], environ={'HAEJO_LIVE_EPOCH': EPOCH, 'HAEJO_HELPER_FD': '3'},
                       preflight=lambda: {'verdict': 'ready'}, read_fd=pipes.in_r, write_fd=pipes.out_w,
                       platform='darwin', log=log, flow_directory=spec['store'])
finally:
    current.reset(token)
    log.finish(0)
    log.close()
print(json.dumps({'code': code, 'before': before, 'after': sorted(m for m in watched if m in sys.modules),
                  'replies': pipes.replies(), 'calls': fake.names()}))
'''


class SavedFlowLoadsOnRequest(unittest.TestCase):
    WATCHED = sorted(LauncherPathStaysLight.FLOW | LauncherPathStaysLight.FINAL)

    def run_session(self, text):
        try:
            from tests.test_live_flow import expense_snapshot, flow_json
            from tests.test_live_runtime_flow import NAME
        except ImportError:
            from test_live_flow import expense_snapshot, flow_json
            from test_live_runtime_flow import NAME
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
            json.dump({'watched': self.WATCHED, 'items': expense_snapshot()['items'], 'store': store,
                       'text': text}, f, ensure_ascii=False)
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8', 'HOME': home.name, 'TMPDIR': home.name}
        done = subprocess.run([sys.executable, '-I', '-B', '-c', SESSION, str(ROOT), spec], capture_output=True,
                              env=env, cwd=home.name, timeout=60)
        self.assertEqual(0, done.returncode, done.stderr.decode()[-600:])
        logs = Path(home.name, 'Library', 'Application Support', 'Haejo', 'Logs')
        self.assertTrue(sys.platform != 'darwin' or any(logs.rglob('*')), 'live access log kept')
        return json.loads(done.stdout)

    def test_amount_card_runs_the_policy_check_without_flow_modules(self):
        out = self.run_session('2번 행 금액을 3000원으로')
        self.assertEqual([], out['before'])
        self.assertEqual(['haejo.safety'], out['after'])
        card = out['replies'][0]
        self.assertEqual(('confirm', 'set_amount'), (card['state'], card.get('kind')), card)
        self.assertEqual(['scope_window', 'observe', 'release_targets'], out['calls'][:3])
        self.assertNotIn('act', out['calls'])                 # a card never writes by itself

    def test_saved_flow_phrase_loads_flow_modules_then_offers_the_flow_card(self):
        try:
            from tests.test_live_runtime_flow import PHRASE
        except ImportError:
            from test_live_runtime_flow import PHRASE
        out = self.run_session(PHRASE)
        self.assertEqual([], out['before'])
        self.assertLessEqual({'haejo.safety', 'haejo.live_flow', 'haejo.flow', 'haejo.contract'}, set(out['after']))
        card = out['replies'][0]
        self.assertEqual(('confirm', 'flow', 'awaiting_flow_confirmation'),
                         (card['state'], card.get('kind'), card['reason']), card)
        self.assertNotIn('act', out['calls'])


if __name__ == '__main__':
    unittest.main()
