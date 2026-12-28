"""Haejo Live → Tend transport (setup/LiveTend.swift).

Source guards, plus a Swift fixture compiled with the real source. The fixture
drives discovery with a fake `tend mcp` runner and a fake mailbox (previews and
the one send), then runs the real process runner against offline mock `tend`
scripts written to a temporary folder. Nothing here runs the user's `tend`, a
shell, a terminal, opens Tend's socket or touches the network.
"""
from collections import Counter
from pathlib import Path
import importlib.util
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'setup/LiveTend.swift'
FIXTURE = ROOT / 'tests/fixtures/live_tend.swift'
SWIFTC = shutil.which('swiftc')
SENTINEL = 'HAEJO-BODY-SENTINEL'
FIXED_PATH = '/usr/bin:/bin:/usr/sbin:/sbin'

MOCK = r'''#!{python} -I
import json, os, signal, sys, time
here = os.path.dirname(os.path.realpath(__file__))
mode = os.path.basename(os.path.realpath(__file__)).split('-', 1)[1]


def record(**item):
    with open(os.path.join(here, 'record.jsonl'), 'a') as f:
        f.write(json.dumps(item) + '\n')


def send(message):
    sys.stdout.write(json.dumps(message) + '\n')
    sys.stdout.flush()


record(event='start', mode=mode, argv=sys.argv[1:], cwd=os.getcwd(), env=dict(os.environ), pid=os.getpid())
if mode == 'hang':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(60)
    sys.exit(0)
if mode == 'flood':
    try:
        sys.stdout.write('x' * (2 << 20))
        sys.stdout.flush()
    except BrokenPipeError:
        pass
    sys.exit(0)
if sys.argv[1:] != ['mcp']:
    sys.exit(2)
while True:
    raw = sys.stdin.readline()
    if not raw:
        break
    message = json.loads(raw)
    record(event='message', mode=mode, message=message)
    if message.get('id') == 1:
        send({'jsonrpc': '2.0', 'id': 1, 'result': {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}},
                                                    'serverInfo': {'name': 'tend', 'version': '0.10.82'}}})
    elif message.get('id') == 2:
        if message['params']['name'] != 'tend_status':
            sys.exit(3)
        text = json.dumps({'agents': [
            {'kind': 'codex', 'pane': '%31', 'socket': 'default', 'session': 'work',
             'cwd': '/Users/example/haejo', 'state': 'idle'},
            {'kind': 'claude_code', 'pane': '%32', 'socket': 'default', 'session': 'work',
             'cwd': '/Users/example/haejo', 'state': 'stopped'}]})
        send({'jsonrpc': '2.0', 'id': 2, 'result': {'content': [{'type': 'text', 'text': text}]}})
'''


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def body(source, signature):
    """The brace-balanced body following `signature`."""
    start = source.index('{', source.index(signature))
    depth = 0
    for index in range(start, len(source)):
        depth += {'{': 1, '}': -1}.get(source[index], 0)
        if depth == 0:
            return source[start + 1:index]
    raise AssertionError(signature)


class LiveTendSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_contract(self):
        for required in ('actor LiveTendTransport: LiveAgentTransport', 'func destinations() async throws -> [LiveAgentDestination]',
                         'func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery',
                         'protocol LiveTendMailboxDriving: Sendable',
                         'func preview(pane: String, socket: String) async -> LiveAgentDestination?',
                         'extension LiveTendMailbox: LiveTendMailboxDriving {}',
                         'mailbox: any LiveTendMailboxDriving = LiveTendMailbox()',
                         'protocol LiveTendRunning: Sendable', 'struct LiveTendProcessRunner: LiveTendRunning'):
            self.assertIn(required, self.source)

    def test_no_shell_tty_logs_or_ambient_state(self):
        for forbidden in ('ProcessInfo', '/bin/sh', '/bin/zsh', '/bin/bash', '"-c"', 'launchPath', 'tend_send_prompt',
                          'send-keys', 'NSPasteboard', 'print(', 'NSLog', 'os_log', 'Logger', 'write(to', 'history_limit',
                          '"full"', 'UserDefaults', 'URLSession', 'openpty', 'posix_openpt', 'DispatchQueue.main',
                          'waitUntilExit', 'NSHomeDirectory', 'homeDirectoryForCurrentUser', 'temporaryDirectory',
                          'getenv', 'setenv'):
            self.assertNotIn(forbidden, self.source)

    def test_no_cli_send_or_peer_call(self):
        for forbidden in ('tend_call_peer', '"msg"', '"send"', '--preview', '"--json"', 'peerCall', 'acknowledged',
                          'request_id', 'dispatch_id', '"body"', 'user_authorized', '.text'):
            self.assertNotIn(forbidden, self.source)

    def test_send_is_one_mailbox_call(self):
        send = body(self.source, 'func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {')
        self.assertEqual(['guard !Task.isCancelled else { return .unavailable }', 'return await mailbox.send(request)'],
                         [line.strip() for line in send.strip().splitlines()])
        self.assertEqual(1, self.source.count('mailbox.send('))
        self.assertEqual(1, self.source.count('mailbox.preview(pane: c.pane, socket: c.socket)'))

    def test_discovery_bounds(self):
        for required in ('static let candidateLimit = 100', 'static let previewWidth = 4', 'withTaskGroup',
                         'call("tend_status", ["include_capture": false])', 'Candidate(d) == c',
                         'UUID(uuidString: d.agentSessionID) != nil', 'try Task.checkCancellation()'):
            self.assertIn(required, self.source)
        self.assertNotIn('candidateLimit = 6', self.source)

    def test_whole_refresh_budget(self):
        """One monotonic budget covers the status call and every preview; spent means unavailable."""
        budget = re.search(r'static let refreshBudget: TimeInterval = (\d+)', self.source)
        status = re.search(r'static let statusTimeout: TimeInterval = (\d+)', self.source)
        self.assertTrue(budget and status)
        self.assertTrue(6 <= int(budget.group(1)) <= 8)
        self.assertLess(int(status.group(1)), int(budget.group(1)))
        self.assertIn('clock_gettime_nsec_np(CLOCK_MONOTONIC)', self.source)
        self.assertNotIn('Date()', self.source)
        destinations = body(self.source, 'func destinations() async throws -> [LiveAgentDestination] {')
        # The status call lives in the one helper both listings share, under the caller's deadline.
        self.assertIn('let deadline = Deadline(clock: clock, end: clock() + budget)', destinations)
        self.assertIn('try await listed(deadline)', destinations)
        self.assertIn('guard let found else { throw LiveTendError.unavailable }', destinations)
        listed = body(self.source, 'private func listed(_ deadline: Deadline)')
        self.assertIn('timeout: min(Self.statusTimeout, deadline.remaining)', listed)
        self.assertEqual(2, listed.count('guard !deadline.exhausted else { throw LiveTendError.unavailable }'))
        self.assertLess(listed.index('guard !deadline.exhausted'), listed.index('runner.run('))
        previews = body(self.source, 'static func previews(')
        self.assertGreaterEqual(previews.count('deadline.exhausted'), 3)
        self.assertIn('group.cancelAll()', previews)
        self.assertIn('return exhausted ? nil : found', previews)
        self.assertLess(previews.index('deadline.exhausted'), previews.index('group.addTask'))

    def test_progressive_scan_bounds(self):
        """scan() shares the status call and checks, keeps width and limit, and is bounded in time."""
        self.assertIn('extension LiveTendTransport: LiveAgentProgressiveTransport', self.source)
        self.assertIn('func scan(_ update: @escaping @Sendable (LiveAgentScan) async -> Void) async throws -> LiveAgentScan',
                      self.source)
        budget = re.search(r'static let scanBudget: TimeInterval = (\d+)', self.source)
        self.assertTrue(budget and 8 < int(budget.group(1)) <= 40)
        scan = body(self.source, 'func scan(_ update:')
        for required in ('try Task.checkCancellation()', 'let deadline = Deadline(clock: clock, end: clock() + scanTime)',
                         'try await listed(deadline)', 'guard let result else { throw CancellationError() }'):
            self.assertIn(required, scan)
        stream = body(self.source, 'static func stream(')
        for required in ('running < previewWidth', 'group.addTask { await confirmed(candidate, mailbox) }',
                         'let snapshot = unambiguous(answers)', 'progress: .scanning', 'group.cancelAll()'):
            self.assertIn(required, stream)
        self.assertGreaterEqual(stream.count('deadline.exhausted'), 2)
        self.assertLess(stream.index('deadline.exhausted'), stream.index('group.addTask'))
        # Snapshots only after an answer inside the budget; never a send, text or capture.
        self.assertLess(stream.index('if deadline.exhausted { exhausted = true; break }', stream.index('group.next()')),
                        stream.index('answers.append(item)'))
        for forbidden in ('mailbox.send', 'include_capture', 'runner.run'):
            self.assertNotIn(forbidden, stream + scan)

    def test_preferred_candidate_is_ordering_only(self):
        """preferCandidate(pane, socket) only reorders eligible rows; it never adds, keeps or sends."""
        self.assertIn('nonisolated var preferCandidate: (@Sendable (String, String) -> Bool)? {', self.source)
        self.assertIn('preferCandidate: (@Sendable (String, String) -> Bool)? = nil', self.source)
        listed = body(self.source, 'private func listed(_ deadline: Deadline)')
        self.assertIn('guard let prefer, prefer(c.pane, c.socket) else { return false }', listed)
        self.assertEqual(1, self.source.count('prefer(c.pane, c.socket)'))
        # The signature's default closure has braces of its own; start after it.
        candidates = body(self.source, 'false }) -> [Candidate]')
        # Asked only about surviving (valid, unconflicted) rows; the limit still applies afterwards.
        self.assertLess(candidates.index('conflicted.contains'), candidates.index('prefer(c)'))
        self.assertIn('return Array((first + rest).prefix(candidateLimit))', candidates)
        prioritized = body(self.source, 'static func prioritized(')
        self.assertIn('return first + busy + others.filter', prioritized)
        for name in ('func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {', 'static func confirmed(',
                     'static func unambiguous(', 'static func stream(', 'static func previews('):
            self.assertNotIn('prefer', body(self.source, name))

    def test_one_bounded_recheck(self):
        """Only scan() rechecks, once, with a fresh status under the same deadline and full previews."""
        pause = re.search(r'static let recheckPause: TimeInterval = ([\d.]+)', self.source)
        reserve = re.search(r'static let recheckReserve: TimeInterval = (\d+)', self.source)
        status = re.search(r'static let statusTimeout: TimeInterval = (\d+)', self.source)
        self.assertTrue(pause and reserve and status)
        self.assertTrue(0 < float(pause.group(1)) <= 1)
        self.assertGreaterEqual(int(reserve.group(1)), int(status.group(1)))
        scan = body(self.source, 'func scan(_ update:')
        self.assertEqual(1, scan.count('try await relisted(deadline)'))
        self.assertEqual(2, scan.count('Self.stream('))
        self.assertNotIn('while', scan)
        self.assertNotIn('for ', scan)
        self.assertIn('if Self.recheckable(listing.candidates, outcome), deadline.remaining >= Self.recheckReserve {', scan)
        self.assertIn('let known = outcome.complete && !(outcome.found.isEmpty && outcome.unconfirmed > 0)', scan)
        relisted = body(self.source, 'private func relisted(_ deadline: Deadline)')
        self.assertIn('guard deadline.remaining >= Self.recheckReserve else { return nil }', relisted)
        self.assertIn('catch is CancellationError { throw CancellationError() }', relisted)
        recheckable = body(self.source, 'static func recheckable(')
        for required in ('!candidates.isEmpty', 'result.complete', 'result.confirmed == 0', 'result.unconfirmed > 0'):
            self.assertIn(required, recheckable)
        for name in ('func destinations() async throws -> [LiveAgentDestination] {',
                     'func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {'):
            self.assertNotIn('recheck', body(self.source, name))
            self.assertNotIn('relisted', body(self.source, name))

    def test_unassigned_rows_need_exact_preview(self):
        """GUI/headless agents listed without a session get it only from an exact preview."""
        for required in ('status["unassigned_agents"]', 'guard other == nil || other is [Any]',
                         'unassigned.prefix(max(0, scanLimit - agents.count))',
                         'if listed == nil, !assigned', 'guard let text = listed as? String else { return nil }',
                         'c.session == nil && valid(Candidate(d)) && Candidate(d) == Candidate(c, session: d.session)'):
            self.assertIn(required, self.source)
        self.assertEqual(1, self.source.count('runner.run('))

    def test_host_is_local_tmux_on_every_row(self):
        """Tend's host is the backend kind: absent, tmux or legacy local only, assigned or not."""
        self.assertIn('static let localHosts: Set<String> = ["tmux", "local"]', self.source)
        self.assertIn('guard let value else { return true }', self.source)
        self.assertIn('guard let text = value as? String else { return false }', self.source)
        candidate = re.search(r'static func candidate\(.*?\n    \}\n', self.source, re.S).group(0)
        guard = candidate[:candidate.index('else { return nil }')]
        self.assertIn('localHost(agent["host"])', guard)
        self.assertNotIn('if !assigned {', candidate)

    def test_fixed_launch(self):
        for required in ('"PATH": Self.path', f'static let path = "{FIXED_PATH}"', '"LANG": "en_US.UTF-8"',
                         'FileHandle.nullDevice', 'URL(fileURLWithPath: "/", isDirectory: true)', 'F_SETNOSIGPIPE',
                         '"/.local/bin/tend"', 'getpwuid_r', 'S_IWGRP | S_IWOTH', 'SIGKILL', 'withTaskCancellationHandler'):
            self.assertIn(required, self.source)
        environment = re.search(r'let environment = \[(.*?)\]\n', self.source).group(1)
        self.assertEqual(['HOME', 'USER', 'PATH', 'LANG'], re.findall(r'"([A-Z]+)":', environment))
        self.assertEqual(['["mcp"]'], re.findall(r'runner\.run\(tend, (\[[^\]]*\])', self.source))
        self.assertEqual(1, self.source.count('runner.run('))


def write_mocks(folder):
    script = MOCK.replace('{python}', sys.executable)
    for name in ('tend-ok', 'tend-hang', 'tend-flood', 'group-writable', 'not-executable'):
        path = folder / name
        path.write_text(script)
        path.chmod(0o755)
    (folder / 'group-writable').chmod(0o775)
    (folder / 'not-executable').chmod(0o644)
    (folder / 'link-ok').symlink_to(folder / 'tend-ok')
    (folder / 'link-bad').symlink_to(folder / 'group-writable')


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveTendFixtureTests(unittest.TestCase):
    def run_fixture(self, *flags):
        with tempfile.TemporaryDirectory() as build, tempfile.TemporaryDirectory() as mocks:
            build, mocks = Path(build), Path(os.path.realpath(mocks))
            shutil.copy2(SOURCE, build / 'LiveTend.swift')
            shutil.copy2(FIXTURE, build / 'main.swift')
            binary = build / 'check'
            built = subprocess.run([SWIFTC, *flags, 'LiveTend.swift', 'main.swift', '-o', str(binary)],
                                   cwd=build, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr)
            own = [line for line in built.stderr.splitlines() if 'warning:' in line and 'LiveTend.swift' in line]
            self.assertEqual([], own)
            write_mocks(mocks)
            env = {'PATH': '/usr/bin:/bin:' + str(mocks), 'HOME': str(mocks), 'TMPDIR': str(build),
                   'HAEJO_SECRET_SENTINEL': 'leak', 'LC_ALL': 'C'}
            result = subprocess.run([str(binary), str(mocks)], capture_output=True, text=True, timeout=120, env=env)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-tend-pass', result.stdout)
            self.check_records(mocks)

    def check_records(self, mocks):
        records = [json.loads(line) for line in (mocks / 'record.jsonl').read_text().splitlines()]
        starts = [item for item in records if item['event'] == 'start']
        account = pwd.getpwuid(os.getuid())
        # One discovery, two hangs, one flood; the send launched nothing.
        self.assertEqual(Counter({'ok': 1, 'hang': 2, 'flood': 1}), Counter(start['mode'] for start in starts))
        self.assertNotIn(SENTINEL, json.dumps(records, ensure_ascii=False))
        for start in starts:
            self.assertEqual('/', start['cwd'])
            env = start['env']
            self.assertEqual({'HOME', 'USER', 'PATH', 'LANG'}, set(env) - {'__CF_USER_TEXT_ENCODING', 'LC_CTYPE'})
            self.assertEqual((account.pw_dir, account.pw_name, FIXED_PATH, 'en_US.UTF-8'),
                             (env['HOME'], env['USER'], env['PATH'], env['LANG']))
            self.assertNotIn('leak', json.dumps(env))
            self.assertEqual(['mcp'], start['argv'])
        calls = [item['message'] for item in records
                 if item['event'] == 'message' and item['message'].get('method') == 'tools/call']
        self.assertEqual(['tend_status'], [call['params']['name'] for call in calls])
        self.assertEqual({'include_capture': False}, calls[0]['params']['arguments'])
        hung = [start['pid'] for start in starts if start['mode'] == 'hang']
        deadline = time.time() + 5
        while any(pid_alive(pid) for pid in hung) and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(any(pid_alive(pid) for pid in hung), 'SIGTERM-ignoring child was not killed')

    def test_swift6(self):
        self.run_fixture('-swift-version', '6')

    def test_swift5(self):
        self.run_fixture('-swift-version', '5')


def live_build_manifest():
    """The Live-on HaejoSetup sources and flags, from the build script itself."""
    spec = importlib.util.spec_from_file_location('live_tend_builder', ROOT / 'setup/build_standalone_preview.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder.setup_source_paths(True), builder.setup_swift_flags(True)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveTendIntegrationTypecheck(unittest.TestCase):
    """LiveTend.swift against the real shared agent types and LiveTendMailbox."""

    def test_live_build(self):
        sources, flags = live_build_manifest()
        for required in ('setup/LiveTend.swift', 'setup/LiveTendMailbox.swift', 'setup/LiveAgentSession.swift'):
            self.assertIn(required, sources)
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([SWIFTC, '-typecheck', *flags, *sources], cwd=ROOT,
                                    capture_output=True, text=True, timeout=600,
                                    env={'PATH': '/usr/bin:/bin', 'TMPDIR': folder, 'HOME': folder})
        self.assertEqual(0, result.returncode, result.stderr[-4000:])
        own = [line for line in result.stderr.splitlines() if 'warning:' in line and 'LiveTend.swift' in line]
        self.assertEqual([], own)


if __name__ == '__main__':
    unittest.main()
