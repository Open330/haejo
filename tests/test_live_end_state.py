"""Haejo Live: how a card's natural expiry and the end of survey marks leave the panel.

tests/fixtures/live_end_state.swift is compiled with the real
setup/LiveController.swift twice: after the stubs of live_controller_check.swift
with a manual clock (both orderings of the runtime's expiry frame and the
session's own card timer, the marks' end and the panel focus), and with the real
setup/LiveChannel.swift (testing build) whose child is a synthetic script in a
temporary directory, so the runtime's stopped reason is seen crossing the real
transport. No window, app activation, microphone, AX, launcher, helper or
network is used.
"""
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / 'setup/LiveController.swift'
CHANNEL = ROOT / 'setup/LiveChannel.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
FIXTURE = ROOT / 'tests/fixtures/live_end_state.swift'
SWIFTC = shutil.which('swiftc')


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def body(source, signature):
    start = source.index(signature)
    opening = source.index('{', start)
    depth = 0
    for index in range(opening, len(source)):
        depth += {'{': 1, '}': -1}.get(source[index], 0)
        if depth == 0:
            return source[opening:index + 1]
    raise AssertionError('unbalanced ' + signature)


class EndStateSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(CONTROLLER.read_text())

    def test_expiry_mapping_is_narrow(self):
        receive = body(self.source, 'private func receive(_ reply: LiveReply, _ current: UInt64)')
        stopped = receive[receive.index('case "stopped":'):receive.index('case "error":')]
        # Only the exact reason, only for an unpressed card on screen, only as
        # the session's own expiry ending; every other stop is as before.
        self.assertIn('reply.reason == "confirmation_expired"', stopped)
        self.assertIn('phase == .confirming', stopped)
        self.assertIn('card != nil', stopped)
        self.assertIn('sentKind == nil', stopped)
        self.assertIn('settle(.expired)', stopped)
        self.assertIn('finish(reply.reason == "user_stop" ? .stopped : .stoppedByRuntime, keepHighlight: false)', stopped)
        for forbidden in ('channel', 'confirm(', 'cancelCard', 'shownAt', 'unresolved'):
            self.assertNotIn(forbidden, stopped)

    def test_marks_end_only_touches_focus(self):
        end = body(self.source, 'private func endMarks() -> Bool')
        self.assertLess(end.index('guard cancelMarks != nil else { return false }'), end.index('focus = nil'))
        for forbidden in ('onFocus', 'generation', 'settle', 'card', 'channel'):
            self.assertNotIn(forbidden, end)

    def test_lifetime_and_lock_unchanged(self):
        self.assertIn('static let cardLifetime: TimeInterval = 30', self.source)
        self.assertIn('static let cardArmDelay: TimeInterval = 0.6', self.source)


def build(folder, wire=False):
    folder = Path(folder)
    shutil.copy2(CONTROLLER, folder / 'LiveController.swift')
    shutil.copy2(ROOT / 'RuntimeStatus.swift', folder / 'RuntimeStatus.swift')
    sources = ['LiveController.swift', 'RuntimeStatus.swift']
    flags = ['-swift-version', '6']
    if wire:
        shutil.copy2(CHANNEL, folder / 'LiveChannel.swift')
        shutil.copy2(ROOT / 'SigningPolicy.swift', folder / 'SigningPolicy.swift')
        shutil.copy2(FIXTURE, folder / 'main.swift')
        sources += ['LiveChannel.swift', 'SigningPolicy.swift']
        flags += ['-D', 'HAEJO_LIVE', '-D', 'HAEJO_LIVE_CHANNEL_TESTING', '-D', 'END_STATE_WIRE']
    else:
        stubs = STUBS.read_text().split('\nvar failures = 0', 1)[0]
        (folder / 'main.swift').write_text(stubs + '\n\n' + FIXTURE.read_text())
    binary = folder / 'check'
    built = subprocess.run([SWIFTC, *flags, *sources, 'main.swift', '-o', str(binary)],
                           cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class EndStateSessionTests(unittest.TestCase):
    def test_session(self):
        with tempfile.TemporaryDirectory() as folder:
            binary, built = build(folder)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stdout[-4000:] + result.stderr[-2000:])
            self.assertIn('live-end-state-pass', result.stdout)


# A synthetic launcher: on the final it shows one card, then ends it with one
# stopped frame, and exits on EOF or SIGTERM. It never reads anything else.
CHILD = r'''
import json, os, signal, sys, time
REASON = __REASON__
signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
def say(obj):
    os.write(1, (json.dumps(obj) + '\n').encode())
buf = b''
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    chunk = os.read(0, 65536)
    if not chunk:
        os._exit(0)
    buf += chunk
    while b'\n' in buf:
        line, buf = buf.split(b'\n', 1)
        frame = json.loads(line)
        if frame.get('type') != 'final':
            continue
        epoch = frame['epoch']
        say({'epoch': epoch, 'state': 'confirm', 'reason': 'awaiting_confirmation', 'kind': 'set_amount',
             'token': 'ef' * 16, 'label': '식비', 'amount': 15000, 'previous': 12000, 'row': 3})
        time.sleep(0.3)
        say({'epoch': epoch, 'state': 'stopped', 'reason': REASON})
os._exit(0)
'''


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class EndStateWireTests(unittest.TestCase):
    def test_runtime_expiry_over_the_real_channel(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name, reason in (('expiring_child', 'confirmation_expired'), ('deadline_child', 'deadline')):
                child = folder / name
                child.write_text(f'#!{sys.executable} -I\n' + CHILD.replace('__REASON__', repr(reason)))
                child.chmod(stat.S_IRWXU)
            binary, built = build(folder, wire=True)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=120,
                                    env={'PATH': '/usr/bin:/bin', 'HOME': str(folder), 'TMPDIR': str(folder)})
            self.assertEqual(0, result.returncode, result.stdout[-4000:] + result.stderr[-2000:])
            self.assertIn('live-end-state-wire-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
