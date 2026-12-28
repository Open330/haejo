"""Haejo Live UI channel: framing, trust and process lifecycle.

The fixture compiles the real setup/LiveChannel.swift with
-D HAEJO_LIVE_CHANNEL_TESTING and drives it against synthetic fake child
scripts written into a temporary directory. No launcher, helper, GUI,
microphone or permission is touched. A separate production compile (without
the testing flag) proves an unsigned launcher is refused before it runs.
"""
from pathlib import Path
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'setup/LiveChannel.swift'
SIGNING = ROOT / 'SigningPolicy.swift'
FIXTURE = ROOT / 'tests/fixtures/live_channel_check.swift'


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


COMMON = r'''
import json, os, re, select, signal, sys, time
ARGS = sys.argv[1:]
EPOCH = ARGS[4] if len(ARGS) == 5 else '0' * 32
MARKERS = __MARKERS__
_buf = b''
def send(**fields):
    fields.setdefault('epoch', EPOCH)
    sys.stdout.write(json.dumps(fields) + '\n'); sys.stdout.flush()
def mark(name):
    open(os.path.join(MARKERS, name), 'w').close()
def line(timeout=None):
    global _buf
    while b'\n' not in _buf:
        if timeout is not None and not select.select([0], [], [], timeout)[0]:
            return None
        chunk = os.read(0, 65536)
        if not chunk:
            return b''
        _buf += chunk
    raw, _buf = _buf.split(b'\n', 1)
    return raw
def messages():
    while True:
        raw = line()
        if not raw:
            return
        yield json.loads(raw)
def drain():
    while line() != b'':
        pass
'''

SCRIPTS = {
    'happy': r'''
problems = []
if ARGS[:4] != ['live', 'com.example.app', '4242', '77'] or not re.fullmatch('[0-9a-f]{32}', EPOCH):
    problems.append('fake_argv')
allowed = {'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', '__CF_USER_TEXT_ENCODING'}
if not set(os.environ) <= allowed or os.environ.get('PATH') != '/usr/bin:/bin:/usr/sbin:/sbin':
    problems.append('fake_env')
if os.getcwd() != '/':
    problems.append('fake_cwd')
if len([fd for fd in map(int, os.listdir('/dev/fd')) if fd > 2]) > 1:
    problems.append('fake_fds')
if os.fstat(2).st_rdev != os.stat('/dev/null').st_rdev:
    problems.append('fake_stderr')
partials = confirms = 0
for msg in messages():
    if problems:
        send(state='error', reason=problems[0]); drain(); break
    if msg.get('epoch') != EPOCH or set(msg) - {'epoch', 'type', 'text', 'token'}:
        send(state='error', reason='fake_frame'); break
    if msg['type'] == 'partial':
        if msg['text'] == 'ignored after final':
            send(state='error', reason='fake_partial_after_final'); break
        partials += 1
        send(state='preview', reason='listening', number=partials, target_frame=[10, 20, 30, 40])
    elif msg['type'] == 'final':
        if msg['text'] != '금액 1200':
            send(state='error', reason='fake_final_text'); break
        send(state='confirm', reason='ready_to_set', kind='set_amount', token='b' * 32, label='금액',
             amount=1200, previous=1000, row=2, window_frame=[0, 0, 800, 600], target_frame=[10, 20, 120, 30])
    elif msg['type'] == 'confirm':
        confirms += 1
        if msg.get('token') != 'b' * 32 or set(msg) != {'epoch', 'type', 'token'}:
            send(state='error', reason='fake_token'); break
        extra = line(timeout=0.3)
        if extra:
            send(state='error', reason='fake_double_confirm'); break
        send(state='dispatched', reason='click_delivered', kind='set_amount', number=confirms)
        send(state='verified', reason='readback_matched', kind='set_amount', amount=1200)  # must stay hidden
        drain(); break
''',
    'malformed': "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nsend(state='preview', reason='ok', text='echo')\ntime.sleep(60)\n",
    'stale': "send(state='preview', reason='ok', epoch='c' * 32)\ntime.sleep(60)\n",
    'oversize': "sys.stdout.write('x' * 20000); sys.stdout.flush()\ntime.sleep(60)\n",
    'eof': "pass\n",
    'early_card': "send(state='confirm', reason='ok', kind='submit', token='b' * 32)\ndrain()\n",
    'early_verified': "for m in messages():\n    send(state='verified', reason='readback_matched')\n",
    'two_cards': "for m in messages():\n    send(state='confirm', reason='ok', kind='submit', token='b' * 32)\n"
                 "    send(state='confirm', reason='ok', kind='submit', token='d' * 32)\n",
    'silent': "drain()\n",
    'chatty': "while True:\n    send(state='preview', reason='listening')\n    time.sleep(0.05)\n",
    'card_wait': "for m in messages():\n    send(state='confirm', reason='ok', kind='submit', token='b' * 32)\n",
    'flood': "for i in range(600):\n    send(state='preview', reason='listening')\ntime.sleep(60)\n",
    'marker_start': "mark('marker_start')\nif os.read(0, 1):\n    mark('marker_data')\n",
    'marker_invalid': "mark('marker_invalid')\n",
    'late': "for m in messages():\n    send(state='located', reason='found', kind='locate', target_frame=[1, 2, 3, 4])\n"
            "    send(state='preview', reason='late')\n    send(state='error', reason='late')\n    time.sleep(60)\n",
    'card_preview': "for m in messages():\n    send(state='confirm', reason='ok', kind='submit', token='b' * 32)\n"
                    "    send(state='preview', reason='late')\n",
    'press_preview': "for m in messages():\n    if m['type'] == 'final':\n"
                     "        send(state='confirm', reason='ok', kind='submit', token='b' * 32)\n"
                     "    else:\n        send(state='preview', reason='stale')\n",
    'press_eof': "for m in messages():\n    if m['type'] == 'final':\n"
                 "        send(state='confirm', reason='ok', kind='submit', token='b' * 32)\n    else:\n        break\n",
    'ref_echo': r'''
R1 = '0123456789abcdef' * 4
for m in messages():
    code = 0 if 'reference' not in m else 1 if m['reference'] == R1 else 2
    if set(m) - {'epoch', 'type', 'text', 'reference'}:
        code = 2
    if m['type'] == 'partial':
        send(state='preview', reason='listening', number=code)
    else:
        send(state='located', reason='found', kind='locate', number=code, reference='fedcba9876543210' * 4)
        drain(); break
''',
    'review': r'''
for m in messages():
    if m['type'] == 'confirm':
        mark('review_confirm')
    elif m['type'] == 'partial':
        send(state='preview', reason='listening')
    else:
        send(state='review', reason='agent_review')
        send(state='confirm', reason='ok', kind='submit', token='b' * 32)
        send(state='preview', reason='late')
        send(state='error', reason='late')
        for later in messages():
            if later.get('type') == 'confirm':
                mark('review_confirm')
        break
''',
    'early_review': "send(state='review', reason='agent_review')\ndrain()\n",
    'card_review': "for m in messages():\n    send(state='confirm', reason='ok', kind='submit', token='b' * 32)\n"
                   "    send(state='review', reason='agent_review')\n",
    'press_review': "for m in messages():\n    if m['type'] == 'final':\n"
                    "        send(state='confirm', reason='ok', kind='submit', token='b' * 32)\n"
                    "    else:\n        send(state='review', reason='agent_review')\n",
    'slow_resolve':"mark('slow_resolve')\ndrain()\n",
    'slow_verify': "open(os.path.join(MARKERS, 'tmp'), 'w').write(str(os.getpid()))\n"
                   "os.rename(os.path.join(MARKERS, 'tmp'), os.path.join(MARKERS, 'slow_verify'))\ndrain()\n",
    'hung':"signal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)\n",
}


def write_scripts(folder):
    markers = folder / 'markers'
    markers.mkdir()
    header = f'#!{sys.executable} -I\n' + COMMON.replace('__MARKERS__', repr(str(markers)))
    for name, body in SCRIPTS.items():
        path = folder / name
        path.write_text(header + body)
        path.chmod(stat.S_IRWXU)


class LiveChannelSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_public_api(self):
        for required in ('@MainActor\nfinal class LiveChannel {', 'init(root: URL) {',
                         'func begin(bundle: String, pid: pid_t, windowID: CGWindowID, '
                         'onReply: @escaping (LiveReply) -> Void)',
                         'func partial(_ text: String)', 'func final(_ text: String)',
                         'func confirm(token: String)', 'func cancel()', 'struct LiveReply',
                         'let windowFrame: CGRect?', 'let targetFrame: CGRect?', 'let number: Int?',
                         'var reference: String? = nil\n', 'func setLocateReference(_ value: String?)',
                         'static func textFrame(epoch: String, type: String, text: String, reference: String? = nil)'):
            self.assertIn(required, self.source)

    def test_reference_never_on_confirm_or_argv(self):
        confirm = self.source[self.source.index('static func confirmFrame'):self.source.index('private static func line')]
        self.assertNotIn('reference', confirm)
        argv = self.source[self.source.index('static func arguments'):self.source.index('static func environment')]
        self.assertNotIn('reference', argv)

    def test_signed_launcher_only_and_fail_closed(self):
        self.assertIn('HaejoSigning.ownTeam()', self.source)
        self.assertIn('HaejoSigning.requirement(identifier: launcherIdentifier, team: team)', self.source)
        self.assertIn('static let launcherIdentifier = "open330.haejo"', self.source)
        self.assertIn('"launcher/haejo"', self.source)
        self.assertIn('SecStaticCodeCheckValidity', self.source)
        self.assertIn('SecCodeCopyGuestWithAttributes', self.source)
        self.assertIn('kSecCSStrictValidate', self.source)
        for forbidden in ('peerRequirement', 'fatalError', 'preconditionFailure', 'exit(', 'try!', '--helper',
                          'Process(', 'NSTask', '/bin/sh', 'bash', 'killpg', 'kill(0', 'kill(-'):
            self.assertNotIn(forbidden, self.source)

    def test_testing_seam_only_in_testing_build(self):
        raw = SOURCE.read_text()
        start = raw.index('#if HAEJO_LIVE_CHANNEL_TESTING')
        end = raw.index('#endif', start)
        self.assertIn('init(testingTrust:', raw[start:end])
        self.assertEqual(1, raw.count('init(testingTrust:'))
        self.assertEqual(1, raw.count('#if HAEJO_LIVE_CHANNEL_TESTING'))

    def test_no_logging_or_sensitive_environment(self):
        for forbidden in ('print(', 'NSLog', 'os_log', 'Logger(', 'FileHandle.standardError', 'BW_SESSION',
                          'HAEJO_LIVE_EPOCH', 'environment[', 'DYLD_'):
            self.assertNotIn(forbidden, self.source)

    def test_private_pipes_and_reset_process_state(self):
        for required in ('POSIX_SPAWN_CLOEXEC_DEFAULT', 'POSIX_SPAWN_SETSIGDEF', 'POSIX_SPAWN_SETSIGMASK',
                         'F_SETNOSIGPIPE', 'O_NONBLOCK', '"/dev/null"', 'FD_CLOEXEC', 'WNOHANG',
                         'makeProcessSource', 'SecRandomCopyBytes', 'static let maxFrameBytes = 16 * 1024',
                         'static let maxTextBytes = 4096', 'guard !ticket.cancelled else { return }',
                         'var entry: TimeInterval = 70 ', 'var result: TimeInterval = 30 ',
                         'var card: TimeInterval = 30 ', 'var total: TimeInterval = 165 '):
            self.assertIn(required, self.source)

    def test_agent_review_is_bare_and_only_after_the_final(self):
        self.assertIn('static let reviewReason = "agent_review"', self.source)
        self.assertIn('static let reviewKeys: Set<String> = ["epoch", "state", "reason"]', self.source)
        self.assertIn('guard state == "review", reason == reviewReason, keys == reviewKeys else { throw Refused() }',
                      self.source)
        self.assertIn('"error", "stopped", "surveyed", "review"]', self.source)  # decisive after the final
        before = self.source[self.source.index('decisiveBeforeFinal'):self.source.index('\n', self.source.index('decisiveBeforeFinal'))]
        self.assertNotIn('review', before)
        for name in ('whileCard', 'afterPress'):
            start = self.source.index(f'static let {name}')
            self.assertNotIn('review', self.source[start:self.source.index('\n', start)])
        self.assertIn('reply.state == "review" {\n            allowed = session.finalQueued', self.source)

    def test_signals_only_reach_the_exact_unreaped_child(self):
        kills = re.findall(r'\bkill\(([^,]+),', self.source)
        self.assertEqual(['pid', 'pid'], [k.strip() for k in kills])
        self.assertIn('guard !reap() else { return }', self.source)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveChannelLifecycleTests(unittest.TestCase):
    def compile(self, folder, flags, main):
        shutil.copy2(SOURCE, folder / 'LiveChannel.swift')
        shutil.copy2(SIGNING, folder / 'SigningPolicy.swift')
        (folder / 'main.swift').write_text(main)
        binary = folder / 'check'
        argv = ['swiftc', *flags, 'LiveChannel.swift', 'SigningPolicy.swift', 'main.swift', '-o', str(binary)]
        if target():
            argv[1:1] = ['-target', target()]
        built = subprocess.run(argv, cwd=folder, capture_output=True, text=True, timeout=300)
        self.assertEqual(0, built.returncode, built.stderr)
        self.assertNotIn('warning:', built.stderr)
        return binary

    def run_fixture(self, *flags):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder).resolve()
            build = folder / 'build'
            build.mkdir()
            write_scripts(folder)
            binary = self.compile(build, ['-D', 'HAEJO_LIVE', '-D', 'HAEJO_LIVE_CHANNEL_TESTING', *flags],
                                  FIXTURE.read_text())
            env = {key: value for key, value in os.environ.items() if key in ('HOME', 'PATH', 'LANG', 'TMPDIR')}
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=180, env=env)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-channel-pass', result.stdout)

    def test_swift5_mode_compiles_cleanly(self):
        # Behaviour is identical in both modes; one run (Swift 6 below) suffices.
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copy2(SOURCE, folder / 'LiveChannel.swift')
            shutil.copy2(SIGNING, folder / 'SigningPolicy.swift')
            shutil.copy2(FIXTURE, folder / 'main.swift')
            argv = ['swiftc', '-typecheck', '-D', 'HAEJO_LIVE', '-D', 'HAEJO_LIVE_CHANNEL_TESTING',
                    'LiveChannel.swift', 'SigningPolicy.swift', 'main.swift']
            if target():
                argv[1:1] = ['-target', target()]
            built = subprocess.run(argv, cwd=folder, capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr)
            self.assertNotIn('warning:', built.stderr)

    def test_lifecycle_swift6_strict_concurrency(self):
        self.run_fixture('-swift-version', '6')

    def test_production_build_refuses_unsigned_launcher_before_running_it(self):
        main = '''
import CoreGraphics
import Foundation
let root = URL(fileURLWithPath: CommandLine.arguments[1])
var reasons: [String] = []
MainActor.assumeIsolated {
    let channel = LiveChannel(root: root)
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { reasons.append($0.state + "/" + $0.reason) }
    channel.final("금액 1")
    let missing = LiveChannel(root: root.appendingPathComponent("missing"))
    missing.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { reasons.append($0.state + "/" + $0.reason) }
    let end = Date().addingTimeInterval(10)
    while reasons.count < 2 && Date() < end { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.01)) }
}
print(reasons.sorted().joined(separator: ","))
'''
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder).resolve()
            build = folder / 'build'
            build.mkdir()
            runtime = folder / 'runtime'
            (runtime / 'launcher').mkdir(parents=True)
            sentinel = folder / 'ran'
            launcher = runtime / 'launcher/haejo'
            launcher.write_text(f'#!/bin/sh\n: > {sentinel}\n')
            launcher.chmod(stat.S_IRWXU)
            (runtime / 'missing').mkdir()
            binary = self.compile(build, ['-D', 'HAEJO_LIVE', '-swift-version', '6'], main)
            result = subprocess.run([str(binary), str(runtime)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stderr)
            # The unsigned test binary has no team: refused before any launch.
            self.assertEqual('error/launcher_untrusted,error/signing_unavailable', result.stdout.strip())
            self.assertFalse(sentinel.exists())


if __name__ == '__main__':
    unittest.main()
