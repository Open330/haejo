"""Haejo Live's native Tend mailbox: one reviewed draft, one local socket send, no fallbacks.

tests/fixtures/live_tend_mailbox.swift is compiled with the real setup/LiveTendMailbox.swift and
setup/LiveAgentSession.swift, plus LiveText, the speech declarations and DesktopSession copied
verbatim from setup/. It only ever talks to a fake Tend served here on a temporary socket; the
real /tmp/tend-<uid>.sock is never touched, and nothing is launched, shown or recorded.
"""
from pathlib import Path
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
MAILBOX = ROOT / 'setup/LiveTendMailbox.swift'
SESSION = ROOT / 'setup/LiveAgentSession.swift'
FIXTURE = ROOT / 'tests/fixtures/live_tend_mailbox.swift'
SWIFTC = shutil.which('swiftc')

SESSION_ID = '0b6f7a52-1c2d-4e5f-8a9b-0c1d2e3f4a5b'
DISPATCH = '7d444840-9dc0-11d1-b245-5ffdce74fad2'
TEXT = 'README 오타를 고쳐 주세요.\n두 번째 줄: "인용" \\ 끝 </script> \u00e9'
ORIGIN = {'pane': '%42', 'socket': 'default', 'console': True}
RECIPIENT = {'pane': '%42', 'agent_session_id': SESSION_ID, 'agent_kind': 'codex',
             'cwd': '/Users/someone/work/haejo', 'tmux_session_name': 'work', 'socket': 'default',
             'draining': False, 'launch_purpose': 'primary', 'state': 'idle'}
HELLO = {'ok': True, 'protocol': 6, 'min_protocol': 1, 'max_protocol': 6,
         'capabilities': ['collaboration_dispatch_v1', 'collaboration_user_authorized_v2', 'other']}
CONTEXT = {'ok': True, 'protocol': 6, 'resolved_recipient': RECIPIENT}
RECEIPT = {'ok': True, 'protocol': 6, 'collaboration_request': {
    'id': 'dispatch-' + DISPATCH, 'dispatch_id': DISPATCH, 'status': 'queued', 'expects_reply': True,
    'to': {'pane': '%42', 'agent_session_id': SESSION_ID, 'agent_kind': 'codex', 'socket': 'default'}}}
HANG = 'hang'
SUMMARY = '이 페이지 요약:\n- 첫째 항목 "인용" \\ </script>\n- 둘째 항목 \u00e9 👨\u200d👩\u200d👧'
PEEK = {'ok': True, 'protocol': 6, 'collaboration_request': {
    'id': 'dispatch-' + DISPATCH, 'dispatch_id': DISPATCH, 'status': 'completed', 'expects_reply': True,
    'user_authorized': True, 'kind': 'question', 'body': 'SECRET-REQUEST-TEXT',
    'from': {'console': True, 'pane': '%42', 'agent_session_id': 'SECRET-FROM'},
    'to': {'pane': '%42', 'agent_session_id': SESSION_ID, 'agent_kind': 'codex', 'socket': 'default',
           'cwd': '/Users/someone/work/haejo', 'tmux_session_name': 'work'},
    'reply': {'status': 'completed', 'body': SUMMARY, 'from': 'SECRET-REPLY-FROM', 'artifacts': ['SECRET-ART']}}}


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def declaration(source, signature):
    start = source.index(signature)
    depth = 0
    for index in range(source.index('{', start), len(source)):
        depth += {'{': 1, '}': -1}.get(source[index], 0)
        if depth == 0:
            return source[start:index + 1]
    raise AssertionError('unbalanced ' + signature)


def support():
    controller = (ROOT / 'setup/LiveController.swift').read_text()
    speech = (ROOT / 'setup/LiveSpeech.swift').read_text()
    permission = (ROOT / 'setup/PermissionState.swift').read_text()
    parts = [declaration(controller, 'enum LiveText {'),
             declaration(controller, '@MainActor protocol LiveSpeechDriving: AnyObject {'),
             declaration(speech, 'enum LiveSpeechEvent: Equatable, Sendable {'),
             declaration(speech, 'enum LiveSpeechReason {'),
             declaration(permission, 'enum DesktopSession {')]
    return 'import Foundation\nimport CoreGraphics\n\n' + '\n\n'.join(parts) + '\n'


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return ['-target', f'arm64-apple-macos{found.group(1)}'] if found else []


def build(folder, version):
    (folder / 'Support.swift').write_text(support())
    shutil.copy2(SESSION, folder / 'LiveAgentSession.swift')
    shutil.copy2(MAILBOX, folder / 'LiveTendMailbox.swift')
    shutil.copy2(FIXTURE, folder / 'main.swift')
    return subprocess.run([SWIFTC, *target(), '-swift-version', version, 'Support.swift', 'LiveAgentSession.swift',
                           'LiveTendMailbox.swift', 'main.swift', '-o', 'check'],
                          cwd=folder, capture_output=True, text=True, timeout=600)


def with_(base, **changes):
    merged = json.loads(json.dumps(base))
    merged.update(changes)
    return merged


def receipt(**changes):
    request = with_(RECEIPT['collaboration_request'], **changes)
    return with_(RECEIPT, collaboration_request=request)


def peek(drop=(), reply_drop=(), reply=None, **changes):
    """PEEK with request fields changed or dropped; reply=dict merges into the reply object."""
    request = with_(PEEK['collaboration_request'], **changes)
    if reply is not None and isinstance(request.get('reply'), dict):
        request['reply'] = with_(request['reply'], **reply)
    for key in drop:
        request.pop(key, None)
    for key in reply_drop:
        request['reply'].pop(key, None)
    return with_(PEEK, collaboration_request=request)


class FakeTend:
    """A scripted Tend on a temporary socket. replies maps kind -> dict, raw bytes, HANG or (delay, reply)."""

    def __init__(self, path, replies, mode=0o600):
        self.path, self.replies = str(path), replies
        self.lines, self.messages, self.connections = [], [], 0
        self.stop = threading.Event()
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        os.chmod(self.path, mode)
        self.server.listen(8)
        self.server.settimeout(0.05)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.server.accept()
            except (socket.timeout, OSError):
                continue
            self.connections += 1
            with conn:
                self.handle(conn)

    def handle(self, conn):
        conn.settimeout(5)
        data = b''
        while not data.endswith(b'\n'):
            try:
                chunk = conn.recv(65536)
            except OSError:
                return
            if not chunk:
                break
            data += chunk
        if not data:
            return
        self.lines.append(data)
        message = json.loads(data)
        self.messages.append(message)
        reply = self.replies.get(message.get('kind'))
        if isinstance(reply, tuple):
            time.sleep(reply[0])
            reply = reply[1]
        if reply == HANG:
            self.stop.wait(10)
            return
        if reply is None:
            return
        payload = reply if isinstance(reply, bytes) else json.dumps(reply).encode() + b'\n'
        try:
            conn.sendall(payload)
        except OSError:
            pass

    def close(self):
        self.stop.set()
        self.thread.join(5)
        self.server.close()

    def kinds(self):
        return [message.get('kind') for message in self.messages]


class MailboxSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(MAILBOX.read_text())

    def test_no_processes_environment_files_logs_or_ui(self):
        for forbidden in ('Process(', 'posix_spawn', 'system(', 'popen', 'ProcessInfo', 'getenv', 'environ',
                          'FileManager', 'NSPasteboard', 'URLSession', 'print(', 'NSLog', 'os_log', 'Logger',
                          'import AppKit', 'NSApp', 'UserDefaults', 'CommandLine', 'tend mcp', 'retry',
                          'agent_id', '"sender"'):
            self.assertNotIn(forbidden, self.source)

    def test_local_owner_only_socket(self):
        for required in ('struct LiveTendMailbox: Sendable', 'init() {',
                         'func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery',
                         '"/tmp/tend-\\(getuid()).sock"', 'DesktopSession.current() == .available',
                         'lstat(path, &info)', 'mode_t(S_IFSOCK)', 'info.st_uid == uid', 'info.st_mode & 0o077 == 0',
                         'socket(AF_UNIX, SOCK_STREAM, 0)', 'SO_NOSIGPIPE', 'FD_CLOEXEC', 'O_NONBLOCK',
                         'getpeereid(fd, &peerUID, &peerGID) == 0, peerUID == uid', 'responseLimit = 64 * 1024',
                         'console: true', '"session:" + target.agentSessionID', 'userAuthorized: true'):
            self.assertIn(required, self.source)

    def test_one_draft_write_site(self):
        send = declaration(self.source, 'func send(_ request: LiveAgentRequest)')
        self.assertEqual(1, send.count('body: request.text'))
        self.assertEqual(1, send.count('Wire.write('))
        self.assertIn('guard !Task.isCancelled, available() else { Darwin.close(fd); return .unavailable }', send)

    def test_preview_is_one_read_only_context_line(self):
        preview = declaration(self.source, 'func preview(pane: String, socket: String) async -> LiveAgentDestination?')
        self.assertEqual(1, preview.count('exchange('))
        self.assertIn('Envelope(kind: "collaboration_context", origin: origin, previewTarget: pane)', preview)
        self.assertIn('Origin(pane: pane, socket: socket, console: true)', preview)
        for forbidden in ('Wire.', '"hello"', 'collaboration_send', 'Dispatch(', 'request'):
            self.assertNotIn(forbidden, preview)
        eligible = declaration(self.source, 'func eligible(for target: LiveAgentDestination)')
        self.assertIn('launchPurpose == "primary"', eligible)

    def test_answer_is_one_read_only_peek_line(self):
        answer = declaration(self.source, 'func answer(for target: LiveAgentDestination, dispatchID: UUID) async '
                                          '-> (state: String, body: String)?')
        self.assertEqual(1, answer.count('exchange('))
        self.assertIn('Envelope(kind: "collaboration_peek", origin: origin, view: "full", requestId: "dispatch-" + id)',
                      answer)
        self.assertIn('Origin(pane: target.pane, socket: target.socket, console: true)', answer)
        self.assertIn('guard Self.wellFormed(target), !Task.isCancelled, available() else { return nil }', answer)
        for forbidden in ('Wire.', '"hello"', 'collaboration_send', 'collaboration_context', 'Dispatch(',
                          'request.text', 'while', 'repeat', 'sleep', 'ack', 'claim'):
            self.assertNotIn(forbidden, answer)

    def test_wait_answer_is_one_read_only_wait_line_with_the_same_check(self):
        wait = declaration(self.source, 'func waitAnswer(for target: LiveAgentDestination, dispatchID: UUID) async '
                                        '-> (state: String, body: String)?')
        self.assertEqual(1, wait.count('exchange('))
        self.assertIn('Envelope(kind: "collaboration_wait", origin: origin, view: "full", requestId: "dispatch-" + id,\n'
                      '                     timeoutSecs: Self.answerWaitSeconds)', wait)
        self.assertIn('Origin(pane: target.pane, socket: target.socket, console: true)', wait)
        self.assertIn('guard Self.wellFormed(target), !Task.isCancelled, available() else { return nil }', wait)
        # The same exact decoder as answer: Peek, peek.answer(id, target), cancellation checked after.
        self.assertIn('let peek: Peek? = await exchange(', wait)
        self.assertIn('guard let peek, !Task.isCancelled, let found = peek.answer(id, target) else { return nil }', wait)
        for forbidden in ('Wire.', '"hello"', 'collaboration_send', 'collaboration_context', 'collaboration_peek',
                          'Dispatch(', 'request.text', 'while', 'repeat', 'sleep', 'ack', 'claim'):
            self.assertNotIn(forbidden, wait)
        self.assertIn('static let answerWaitSeconds = 2', self.source)
        # Only the wait line carries a timeout; the peek line keeps its shape.
        self.assertEqual(1, self.source.count('timeoutSecs: Self.answerWaitSeconds'))
        answer = declaration(self.source, 'func answer(for target: LiveAgentDestination, dispatchID: UUID) async '
                                          '-> (state: String, body: String)?')
        self.assertNotIn('timeoutSecs', answer)
        self.assertIn('stepMilliseconds: Int = 3000, callMilliseconds: Int = 10000', self.source)

    def test_reply_requires_newline_framing(self):
        read = declaration(self.source, 'static func read(_ fd: Int32')
        self.assertIn('} else if count == 0 {\n                return nil\n', read)
        self.assertNotIn('Data(buffer)', read)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class MailboxBehaviourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build_dir = tempfile.TemporaryDirectory()
        folder = Path(cls.build_dir.name)
        built = build(folder, '6')
        if built.returncode != 0:
            cls.build_dir.cleanup()
            raise AssertionError(built.stderr[-4000:])
        cls.warnings = built.stderr
        cls.binary = folder / 'check'

    @classmethod
    def tearDownClass(cls):
        cls.build_dir.cleanup()

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix='hjm')
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 't.sock'
        self.assertLess(len(str(self.path)), 100)

    def serve(self, replies, mode=0o600):
        fake = FakeTend(self.path, replies, mode)
        self.addCleanup(fake.close)
        return fake

    def run_check(self, mode='send', step=1000, total=4000):
        result = subprocess.run([str(self.binary), str(self.path), mode, str(step), str(total)],
                                capture_output=True, text=True, timeout=30,
                                env={'PATH': '/usr/bin:/bin', 'HOME': self.folder.name, 'TMPDIR': self.folder.name})
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        found = re.fullmatch(r'delivery=(\S+) elapsed=(\d+)\n', result.stdout)
        self.assertIsNotNone(found, result.stdout)
        return found.group(1), int(found.group(2))

    def replies(self, **changes):
        base = {'hello': HELLO, 'collaboration_context': CONTEXT, 'collaboration_send': RECEIPT}
        base.update(changes)
        return base

    def assert_not_sent(self, fake):
        self.assertNotIn('collaboration_send', fake.kinds())
        self.assertNotIn('오타를'.encode(), b''.join(fake.lines))

    def test_builds_without_warnings(self):
        self.assertNotIn('warning:', self.warnings)

    def test_swift5_builds_without_warnings(self):
        with tempfile.TemporaryDirectory() as folder:
            built = build(Path(folder), '5')
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)

    def test_exact_three_requests_and_queued_receipt(self):
        fake = self.serve(self.replies())
        self.assertEqual('queued:dispatch-' + DISPATCH, self.run_check()[0])
        self.assertEqual(3, fake.connections)
        self.assertEqual([{'protocol': 6, 'kind': 'hello', 'client': 'haejo-live'},
                          {'protocol': 6, 'kind': 'collaboration_context', 'origin': ORIGIN,
                           'preview_target': 'session:' + SESSION_ID},
                          {'protocol': 6, 'kind': 'collaboration_send', 'origin': ORIGIN,
                           'target': 'session:' + SESSION_ID, 'view': 'metadata',
                           'request': {'dispatch_id': DISPATCH, 'kind': 'question', 'work_mode': 'read_only',
                                       'body': TEXT, 'paths': [], 'expects_reply': True,
                                       'user_authorized': True}}], fake.messages)
        for line in fake.lines:
            self.assertEqual(1, line.count(b'\n'))
            self.assertTrue(line.endswith(b'\n'))

    def test_execute_mode_and_claimed_or_completed_receipts(self):
        for status in ('claimed', 'completed'):
            with self.subTest(status=status):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(collaboration_send=receipt(status=status)))
                self.assertEqual('queued:dispatch-' + DISPATCH, self.run_check('execute')[0])
                request = fake.messages[-1]['request']
                self.assertEqual(('task', 'execute'), (request['kind'], request['work_mode']))
                fake.close()

    def test_working_recipient_is_eligible(self):
        self.serve(self.replies(collaboration_context=with_(CONTEXT, resolved_recipient=with_(RECIPIENT,
                                                                                               state='working'))))
        self.assertEqual('queued:dispatch-' + DISPATCH, self.run_check()[0])

    def test_unsupported_hello_is_unavailable_without_send(self):
        cases = {'protocol': with_(HELLO, protocol=5), 'min': with_(HELLO, min_protocol=7),
                 'max': with_(HELLO, max_protocol=5), 'ok': with_(HELLO, ok=False),
                 'capability': with_(HELLO, capabilities=['collaboration_dispatch_v1']),
                 'missing': {'ok': True}, 'malformed': b'{"ok": true,\n', 'wrongtype': with_(HELLO, ok='true'),
                 'oversized': b'{"x":"' + b'a' * 70000 + b'"}\n', 'trailing': json.dumps(HELLO).encode() + b'\n{}\n',
                 'none': None}
        for name, reply in cases.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(hello=reply))
                self.assertEqual('unavailable', self.run_check()[0])
                self.assertEqual(['hello'], fake.kinds())
                fake.close()

    def test_hostile_or_changed_recipient_is_changed_without_send(self):
        cases = {field: with_(RECIPIENT, **{field: value}) for field, value in (
            ('pane', '%43'), ('agent_session_id', '11111111-2222-4333-8444-555555555555'), ('agent_kind', 'claude_code'),
            ('cwd', '/tmp/other'), ('tmux_session_name', 'other'), ('socket', 'evil'), ('draining', True),
            ('state', 'stopped'), ('launch_purpose', 'worker'))}
        for field in ('pane', 'cwd', 'draining', 'state', 'launch_purpose'):
            cases['no-' + field] = {key: value for key, value in RECIPIENT.items() if key != field}
        cases['absent'] = None
        for name, recipient in cases.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                context = with_(CONTEXT, resolved_recipient=recipient)
                if recipient is None:
                    context.pop('resolved_recipient')
                fake = self.serve(self.replies(collaboration_context=context))
                self.assertEqual('changed', self.run_check()[0])
                self.assert_not_sent(fake)
                fake.close()

    def test_failed_context_is_unavailable_without_send(self):
        for name, reply in {'ok': with_(CONTEXT, ok=False), 'protocol': with_(CONTEXT, protocol=5),
                            'malformed': b'not json\n', 'hang': HANG}.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(collaboration_context=reply))
                self.assertEqual('unavailable', self.run_check(step=300)[0])
                self.assert_not_sent(fake)
                fake.close()

    def test_unconfirmed_receipts_are_uncertain_and_sent_once(self):
        to = RECEIPT['collaboration_request']['to']
        cases = {'wrong-dispatch': receipt(dispatch_id='00000000-0000-4000-8000-000000000000'),
                 'wrong-id': receipt(id='dispatch-00000000-0000-4000-8000-000000000000'),
                 'upper-id': receipt(id='dispatch-' + DISPATCH.upper(), dispatch_id=DISPATCH.upper()),
                 'hostile-pane': receipt(to=with_(to, pane='%7')),
                 'hostile-session': receipt(to=with_(to, agent_session_id='11111111-2222-4333-8444-555555555555')),
                 'hostile-kind': receipt(to=with_(to, agent_kind='claude_code')),
                 'hostile-socket': receipt(to=with_(to, socket='evil')),
                 'hostile-cwd': receipt(to=with_(to, cwd='/tmp/other')),
                 'no-to': receipt(to=None), 'status': receipt(status='failed'),
                 'no-reply': receipt(expects_reply=False), 'ok': with_(RECEIPT, ok=False),
                 'protocol': with_(RECEIPT, protocol=5), 'empty': {'ok': True, 'protocol': 6},
                 'malformed': b'{"ok":true\n', 'oversized': b'[' + b'1,' * 40000 + b'1]\n',
                 'closed': None, 'hang': HANG}
        for name, reply in cases.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(collaboration_send=reply))
                delivery, elapsed = self.run_check(step=300, total=3000)
                self.assertEqual('uncertain', delivery)
                self.assertEqual(3, fake.connections)
                self.assertEqual(1, fake.kinds().count('collaboration_send'))
                self.assertEqual(1, b''.join(fake.lines).count('오타를'.encode()))
                self.assertEqual(TEXT, fake.messages[-1]['request']['body'])
                self.assertLess(elapsed, 2500)
                fake.close()

    def test_valid_receipt_closed_before_newline_is_uncertain_and_sent_once(self):
        # Tend always ends a reply with LF; a well-formed confirming receipt cut off by EOF is not a receipt.
        for name, reply in {'unterminated': json.dumps(RECEIPT).encode(),
                            'unterminated-claimed': json.dumps(receipt(status='claimed')).encode(),
                            'unterminated-cr': json.dumps(RECEIPT).encode() + b'\r'}.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(collaboration_send=reply))
                delivery, elapsed = self.run_check(step=300, total=3000)
                self.assertEqual('uncertain', delivery)
                self.assertEqual(3, fake.connections)
                self.assertEqual(['hello', 'collaboration_context', 'collaboration_send'], fake.kinds())
                self.assertEqual(1, b''.join(fake.lines).count('오타를'.encode()))
                self.assertLess(elapsed, 2500)
                fake.close()
        with self.subTest('terminated control'):
            self.path.unlink(missing_ok=True)
            self.serve(self.replies(collaboration_send=json.dumps(RECEIPT).encode() + b'\n'))
            self.assertEqual('queued:dispatch-' + DISPATCH, self.run_check()[0])

    def test_unterminated_hello_or_context_is_unavailable_without_send(self):
        for kind, reply in (('hello', json.dumps(HELLO).encode()), ('collaboration_context', json.dumps(CONTEXT).encode())):
            with self.subTest(kind):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(**{kind: reply}))
                self.assertEqual('unavailable', self.run_check(step=300, total=3000)[0])
                self.assert_not_sent(fake)
                fake.close()

    def test_unsafe_socket_paths_are_unavailable_without_contact(self):
        for mode in (0o660, 0o606, 0o620, 0o602, 0o640):
            with self.subTest(mode=oct(mode)):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(), mode)
                self.assertEqual('unavailable', self.run_check()[0])
                self.assertEqual(0, fake.connections)
                fake.close()
        with self.subTest('symlink'):
            self.path.unlink(missing_ok=True)
            real = Path(self.folder.name) / 'r.sock'
            fake = FakeTend(real, self.replies())
            self.addCleanup(fake.close)
            self.path.symlink_to(real)
            self.assertEqual('unavailable', self.run_check()[0])
            self.assertEqual(0, fake.connections)
        with self.subTest('regular file'):
            self.path.unlink()
            self.path.write_text('')
            os.chmod(self.path, 0o600)
            self.assertEqual('unavailable', self.run_check()[0])
        with self.subTest('missing'):
            self.path.unlink()
            self.assertEqual('unavailable', self.run_check()[0])
        with self.subTest('stale'):
            stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stale.bind(str(self.path))
            os.chmod(self.path, 0o600)
            stale.close()
            self.assertEqual('unavailable', self.run_check()[0])

    def test_preflight_refusals_never_contact_tend(self):
        for mode, expected in (('bad-pane', 'changed'), ('bad-session', 'changed'), ('bad-kind', 'changed'),
                               ('stop-word', 'unavailable'), ('untrimmed', 'unavailable'),
                               ('locked', 'unavailable'), ('cancel-early', 'unavailable')):
            with self.subTest(mode):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies())
                self.assertEqual(expected, self.run_check(mode)[0])
                self.assertEqual(0, fake.connections)
                fake.close()

    def test_cancel_or_lock_before_the_write_never_sends(self):
        for mode in ('cancel-during', 'lock-late'):
            with self.subTest(mode):
                self.path.unlink(missing_ok=True)
                fake = self.serve(self.replies(collaboration_context=(0.4, CONTEXT)))
                self.assertEqual('unavailable', self.run_check(mode)[0])
                self.assert_not_sent(fake)
                fake.close()

    def preview_line(self, recipient):
        return '|'.join(['preview', recipient['pane'], recipient['agent_session_id'], recipient['agent_kind'],
                         recipient['cwd'], recipient['tmux_session_name'], recipient['socket']])

    def test_preview_matching_recipient_is_one_context_line(self):
        for name, recipient in {'idle': RECIPIENT, 'working': with_(RECIPIENT, state='working'),
                                'claude': with_(RECIPIENT, agent_kind='claude_code')}.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                fake = self.serve({'collaboration_context': with_(CONTEXT, resolved_recipient=recipient)})
                self.assertEqual(self.preview_line(recipient), self.run_check('preview')[0])
                self.assertEqual(1, fake.connections)
                self.assertEqual([{'protocol': 6, 'kind': 'collaboration_context', 'origin': ORIGIN,
                                   'preview_target': '%42'}], fake.messages)
                self.assertEqual(1, fake.lines[0].count(b'\n'))
                fake.close()

    def test_preview_rejects_swapped_worker_or_unsafe_recipient(self):
        cases = {f'{field}={value!r}': with_(RECIPIENT, **{field: value}) for field, value in (
            ('pane', '%43'), ('socket', 'other'), ('launch_purpose', 'worker'), ('launch_purpose', 'Primary'), ('draining', True),
            ('state', 'stopped'), ('agent_kind', 'shell'), ('agent_session_id', 'not-a-uuid'),
            ('cwd', ''), ('cwd', '/tmp/a\nb'), ('tmux_session_name', 'w\u0000'), ('draining', 'false'))}
        cases['swapped'] = with_(RECIPIENT, pane='%7', socket='default')
        for field in ('pane', 'socket', 'launch_purpose', 'draining', 'state', 'agent_session_id', 'agent_kind',
                      'cwd', 'tmux_session_name'):
            cases['no-' + field] = {key: value for key, value in RECIPIENT.items() if key != field}
        replies = {name: with_(CONTEXT, resolved_recipient=recipient) for name, recipient in cases.items()}
        replies.update({'absent': {'ok': True, 'protocol': 6}, 'ok': with_(CONTEXT, ok=False),
                        'protocol': with_(CONTEXT, protocol=5), 'malformed': b'{"ok":true\n',
                        'trailing': json.dumps(CONTEXT).encode() + b'\n{}\n',
                        'unterminated': json.dumps(CONTEXT).encode(),
                        'oversized': b'{"x":"' + b'a' * 70000 + b'"}\n', 'closed': None, 'hang': HANG})
        for name, reply in replies.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                fake = self.serve({'collaboration_context': reply})
                delivery, elapsed = self.run_check('preview', step=300, total=3000)
                self.assertEqual('none', delivery)
                self.assertEqual(1, fake.connections)
                self.assertEqual(['collaboration_context'], fake.kinds())
                self.assertLess(elapsed, 2500)
                fake.close()

    def test_preview_disabled_or_invalid_never_contacts_tend(self):
        for mode in ('preview-locked', 'preview-cancel', 'preview-bad-pane', 'preview-long-pane',
                     'preview-empty-socket', 'preview-bad-socket', 'preview-long-socket'):
            with self.subTest(mode):
                self.path.unlink(missing_ok=True)
                fake = self.serve({'collaboration_context': CONTEXT})
                self.assertEqual('none', self.run_check(mode)[0])
                self.assertEqual(0, fake.connections)
                fake.close()
        with self.subTest('unsafe socket file'):
            self.path.unlink(missing_ok=True)
            fake = self.serve({'collaboration_context': CONTEXT}, 0o660)
            self.assertEqual('none', self.run_check('preview')[0])
            self.assertEqual(0, fake.connections)

    def answer(self, reply, mode='answer', step=1000, total=4000):
        """(state, body) or None from one answer run against a fake serving only collaboration_peek."""
        self.path.unlink(missing_ok=True)
        fake = self.serve({'collaboration_peek': reply})
        delivery, elapsed = self.run_check(mode, step, total)
        fake.close()
        self.fake, self.elapsed = fake, elapsed
        if delivery == 'none':
            return None
        found = re.fullmatch(r'answer:([a-z]+):([A-Za-z0-9+/=]*)', delivery)
        self.assertIsNotNone(found, delivery)
        return found.group(1), base64.b64decode(found.group(2)).decode()

    def test_answer_request_shape_is_one_peek_line(self):
        self.assertEqual(('completed', SUMMARY), self.answer(PEEK))
        self.assertEqual(1, self.fake.connections)
        self.assertEqual([{'protocol': 6, 'kind': 'collaboration_peek', 'origin': ORIGIN, 'view': 'full',
                           'request_id': 'dispatch-' + DISPATCH}], self.fake.messages)
        self.assertEqual(1, self.fake.lines[0].count(b'\n'))
        self.assertNotIn('오타를'.encode(), self.fake.lines[0])

    def test_answer_states(self):
        cases = {
            'queued': (peek(status='queued', drop=('reply',)), ('queued', '')),
            'claimed': (peek(status='claimed', drop=('reply',)), ('claimed', '')),
            'claimed-null-reply': (with_(PEEK, collaboration_request=with_(
                PEEK['collaboration_request'], status='claimed', reply=None)), ('claimed', '')),
            'blocked': (peek(status='blocked', reply={'status': 'blocked', 'body': '로그인이 필요합니다.'}),
                        ('blocked', '로그인이 필요합니다.')),
            'declined': (peek(status='declined', reply={'status': 'declined', 'body': '안 합니다'}),
                         ('declined', '안 합니다')),
            'failed': (peek(status='failed', reply={'status': 'failed', 'body': ''}), ('failed', '')),
            'expired-no-reply': (peek(status='expired', drop=('reply',)), ('expired', '')),
            'cancelled-no-body': (peek(status='cancelled', reply={'status': 'cancelled'}, reply_drop=('body',)),
                                  ('cancelled', '')),
            'expired-body': (peek(status='expired', reply={'status': 'expired', 'body': '시간 초과'}),
                             ('expired', '시간 초과')),
            'receiver-offline-history': (with_(PEEK, resolved_recipient=None, online=False), ('completed', SUMMARY)),
        }
        # A queued/claimed request that already carries a reply is inconsistent.
        cases['claimed-with-reply'] = (peek(status='claimed'), None)
        for name, (reply, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(expected, self.answer(reply))
                self.assertEqual(['collaboration_peek'], self.fake.kinds())
                self.assertEqual(1, self.fake.connections)

    def test_answer_malicious_or_mismatched_replies_are_none(self):
        to = PEEK['collaboration_request']['to']
        other = '00000000-0000-4000-8000-000000000000'
        cases = {
            'ok': with_(PEEK, ok=False), 'ok-string': with_(PEEK, ok='true'), 'protocol': with_(PEEK, protocol=5),
            'no-protocol': {key: value for key, value in PEEK.items() if key != 'protocol'},
            'no-request': {'ok': True, 'protocol': 6}, 'request-null': with_(PEEK, collaboration_request=None),
            'wrong-id': peek(id='dispatch-' + other), 'bare-id': peek(id=DISPATCH),
            'upper-id': peek(id='dispatch-' + DISPATCH.upper(), dispatch_id=DISPATCH.upper()),
            'wrong-dispatch': peek(dispatch_id=other), 'prefixed-dispatch': peek(dispatch_id='dispatch-' + DISPATCH),
            'no-id': peek(drop=('id',)), 'no-dispatch': peek(drop=('dispatch_id',)),
            'to-pane': peek(to=with_(to, pane='%7')), 'to-session': peek(to=with_(to, agent_session_id=other)),
            'to-kind': peek(to=with_(to, agent_kind='claude_code')), 'to-socket': peek(to=with_(to, socket='evil')),
            'to-cwd': peek(to=with_(to, cwd='/tmp/other')), 'to-tmux': peek(to=with_(to, tmux_session_name='x')),
            'no-to': peek(drop=('to',)), 'to-string': peek(to='%42'),
            'from-agent': peek(**{'from': {'console': False}}), 'from-string': peek(**{'from': {'console': 'true'}}),
            'no-from': peek(drop=('from',)), 'from-no-console': peek(**{'from': {'pane': '%42'}}),
            'not-authorized': peek(user_authorized=False), 'no-authorized': peek(drop=('user_authorized',)),
            'no-expects': peek(expects_reply=False), 'no-expects-field': peek(drop=('expects_reply',)),
            'unknown-status': peek(status='done', reply={'status': 'done'}), 'no-status': peek(drop=('status',)),
            'status-case': peek(status='Completed', reply={'status': 'Completed'}),
            'completed-no-reply': peek(drop=('reply',)),
            'reply-null': with_(PEEK, collaboration_request=with_(PEEK['collaboration_request'], reply=None)),
            'reply-status-mismatch': peek(reply={'status': 'failed'}),
            'reply-no-status': peek(reply_drop=('status',)), 'completed-no-body': peek(reply_drop=('body',)),
            'body-number': peek(reply={'body': 42}), 'body-list': peek(reply={'body': ['a']}),
            'body-object': peek(reply={'body': {'text': 'hi'}}),
            'reply-string': with_(PEEK, collaboration_request=with_(PEEK['collaboration_request'], reply='completed')),
            'failed-success-text': peek(status='failed', reply={'status': 'completed', 'body': 'completed ok'}),
            'expired-reply-mismatch': peek(status='expired', reply={'status': 'completed'}),
            'queued-with-reply': peek(status='queued'),
            'malformed': b'{"ok":true\n', 'trailing': json.dumps(PEEK).encode() + b'\n{}\n',
            'unterminated': json.dumps(PEEK).encode(), 'oversized': json.dumps(
                peek(reply={'body': 'a' * 70000})).encode() + b'\n',
            'closed': None, 'hang': HANG,
        }
        for name, reply in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.answer(reply, step=300, total=3000))
                self.assertEqual(1, self.fake.connections)
                self.assertLess(self.elapsed, 2500)

    def test_answer_shows_only_the_cleaned_reply_body(self):
        found = self.answer(PEEK)
        for secret in ('SECRET', 'question', '/Users/someone', SESSION_ID, DISPATCH):
            self.assertNotIn(secret, ''.join(found))
        hostile = ('\u202e뒤집기\u202c 앞\r\n둘째\r셋째\x1b[31m빨강\x1b[0m\x00\x07\x7f\x85넷째\u2028다섯\t탭'
                   '\u200b\ufeff\ue000끝 👨\u200d👩\u200d👧 \ufe0f')
        state, body = self.answer(peek(reply={'body': '  \n' + hostile + '\n\n  '}))
        self.assertEqual('completed', state)
        self.assertEqual('뒤집기 앞\n둘째\n셋째[31m빨강[0m\n넷째\n다섯 탭끝 👨\u200d👩\u200d👧 \ufe0f', body)
        for scalar in body:
            self.assertTrue(scalar in '\n\u200d' or (ord(scalar) >= 0x20 and not 0x7f <= ord(scalar) <= 0x9f), repr(scalar))

    def test_answer_long_body_is_capped_on_whole_characters_with_marker(self):
        family = '👨\u200d👩\u200d👧'
        state, body = self.answer(peek(reply={'body': '가' * 3999 + family * 5 + '\n끝'}))
        self.assertEqual(('completed', '가' * 3999 + family + '…'), (state, body))
        exact = '한\n' * 2000
        self.assertEqual(('completed', exact.strip()), self.answer(peek(reply={'body': exact})))

    def test_answer_disabled_or_invalid_never_contacts_tend(self):
        for mode in ('answer-locked', 'answer-cancel', 'answer-bad-pane', 'answer-bad-session', 'answer-bad-kind'):
            with self.subTest(mode):
                self.assertIsNone(self.answer(PEEK, mode))
                self.assertEqual(0, self.fake.connections)
        with self.subTest('unsafe socket file'):
            self.path.unlink(missing_ok=True)
            fake = self.serve({'collaboration_peek': PEEK}, 0o660)
            self.assertEqual('none', self.run_check('answer')[0])
            self.assertEqual(0, fake.connections)

    def wait_answer(self, reply, mode='wait', step=3000, total=10000):
        """(state, body) or None from one waitAnswer run against a fake serving only collaboration_wait."""
        self.path.unlink(missing_ok=True)
        fake = self.serve({'collaboration_wait': reply})
        delivery, elapsed = self.run_check(mode, step, total)
        fake.close()
        self.fake, self.elapsed = fake, elapsed
        if delivery == 'none':
            return None
        found = re.fullmatch(r'answer:([a-z]+):([A-Za-z0-9+/=]*)', delivery)
        self.assertIsNotNone(found, delivery)
        return found.group(1), base64.b64decode(found.group(2)).decode()

    def assert_one_wait_line(self):
        self.assertEqual(1, self.fake.connections)
        self.assertEqual(['collaboration_wait'], self.fake.kinds())
        joined = b''.join(self.fake.lines)
        for forbidden in (b'ack', b'claim', b'hello', b'collaboration_send', b'collaboration_peek'):
            self.assertNotIn(forbidden, joined)
        self.assertNotIn('오타를'.encode(), joined)

    def test_wait_request_shape_is_one_wait_line(self):
        self.assertEqual(('completed', SUMMARY), self.wait_answer(PEEK))
        self.assert_one_wait_line()
        self.assertEqual([{'protocol': 6, 'kind': 'collaboration_wait', 'origin': ORIGIN, 'view': 'full',
                           'request_id': 'dispatch-' + DISPATCH, 'timeout_secs': 2}], self.fake.messages)
        self.assertEqual(1, self.fake.lines[0].count(b'\n'))
        self.assertTrue(self.fake.lines[0].endswith(b'\n'))

    def test_wait_returns_when_tend_answers_terminal_or_times_out_pending(self):
        # Terminal transition part-way through the hold: shown as soon as Tend replies.
        self.assertEqual(('completed', SUMMARY), self.wait_answer((0.8, PEEK)))
        self.assert_one_wait_line()
        self.assertGreaterEqual(self.elapsed, 700)
        self.assertLess(self.elapsed, 2500)
        # Tend's own 2 s timeout with the request still pending fits under the 3 s step.
        for status in ('queued', 'claimed'):
            with self.subTest(status):
                self.assertEqual((status, ''), self.wait_answer((2.0, peek(status=status, drop=('reply',)))))
                self.assert_one_wait_line()
                self.assertLess(self.elapsed, 3000)
        for status, body in (('blocked', '로그인이 필요합니다.'), ('failed', ''), ('declined', '안 합니다')):
            with self.subTest(status):
                self.assertEqual((status, body),
                                 self.wait_answer(peek(status=status, reply={'status': status, 'body': body})))
                self.assert_one_wait_line()

    def test_wait_no_reply_within_the_step_is_none_without_a_second_line(self):
        self.assertIsNone(self.wait_answer(HANG))
        self.assert_one_wait_line()
        self.assertGreaterEqual(self.elapsed, 2800)
        self.assertLess(self.elapsed, 4500)
        self.assertIsNone(self.wait_answer((1.2, PEEK), step=5000, total=600))
        self.assert_one_wait_line()
        self.assertLess(self.elapsed, 1100)

    def test_wait_malicious_or_mismatched_replies_are_none(self):
        to = PEEK['collaboration_request']['to']
        other = '00000000-0000-4000-8000-000000000000'
        cases = {
            'ok': with_(PEEK, ok=False), 'protocol': with_(PEEK, protocol=5), 'no-request': {'ok': True, 'protocol': 6},
            'wrong-id': peek(id='dispatch-' + other), 'wrong-dispatch': peek(dispatch_id=other),
            'upper-id': peek(id='dispatch-' + DISPATCH.upper(), dispatch_id=DISPATCH.upper()),
            'to-pane': peek(to=with_(to, pane='%7')), 'to-session': peek(to=with_(to, agent_session_id=other)),
            'to-socket': peek(to=with_(to, socket='evil')), 'no-to': peek(drop=('to',)),
            'from-agent': peek(**{'from': {'console': False}}), 'not-authorized': peek(user_authorized=False),
            'no-expects': peek(expects_reply=False), 'unknown-status': peek(status='done', reply={'status': 'done'}),
            'completed-no-reply': peek(drop=('reply',)), 'reply-status-mismatch': peek(reply={'status': 'failed'}),
            'failed-success-text': peek(status='failed', reply={'status': 'completed', 'body': 'completed ok'}),
            'queued-with-reply': peek(status='queued'), 'body-number': peek(reply={'body': 42}),
            'malformed': b'{"ok":true\n', 'trailing': json.dumps(PEEK).encode() + b'\n{}\n',
            'unterminated': json.dumps(PEEK).encode(), 'oversized': json.dumps(
                peek(reply={'body': 'a' * 70000})).encode() + b'\n',
            'closed': None,
        }
        for name, reply in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.wait_answer(reply))
                self.assert_one_wait_line()
                self.assertLess(self.elapsed, 2500)

    def test_wait_shows_only_the_cleaned_reply_body(self):
        found = self.wait_answer(PEEK)
        for secret in ('SECRET', 'question', '/Users/someone', SESSION_ID, DISPATCH):
            self.assertNotIn(secret, ''.join(found))
        state, body = self.wait_answer(peek(reply={'body': '  \u202e앞\r\n뒤\x1b\x00\t끝\ue000  '}))
        self.assertEqual(('completed', '앞\n뒤 끝'), (state, body))

    def test_wait_disabled_cancelled_or_invalid_never_contacts_tend(self):
        for mode in ('wait-locked', 'wait-cancel', 'wait-bad-pane', 'wait-bad-session', 'wait-bad-kind'):
            with self.subTest(mode):
                self.assertIsNone(self.wait_answer(PEEK, mode))
                self.assertEqual(0, self.fake.connections)
        with self.subTest('unsafe socket file'):
            self.path.unlink(missing_ok=True)
            fake = self.serve({'collaboration_wait': PEEK}, 0o660)
            self.assertEqual('none', self.run_check('wait', 3000, 10000)[0])
            self.assertEqual(0, fake.connections)

    def test_wait_cancelled_while_held_is_none_after_one_line(self):
        self.assertIsNone(self.wait_answer((1.0, PEEK), 'wait-cancel-during'))
        self.assert_one_wait_line()
        self.assertLess(self.elapsed, 2500)

    def test_whole_call_and_step_timeouts_are_bounded(self):
        fake = self.serve(self.replies(hello=HANG))
        delivery, elapsed = self.run_check(step=300, total=5000)
        self.assertEqual('unavailable', delivery)
        self.assertLess(elapsed, 1500)
        fake.close()
        self.path.unlink()
        fake = self.serve(self.replies(collaboration_context=(1.2, CONTEXT)))
        delivery, elapsed = self.run_check(step=5000, total=600)
        self.assertEqual('unavailable', delivery)
        self.assertLess(elapsed, 1100)
        self.assert_not_sent(fake)


if __name__ == '__main__':
    unittest.main()
