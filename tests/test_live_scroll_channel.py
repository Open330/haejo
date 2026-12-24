"""Haejo Live UI channel: the vertical scroll reply wire.

The fixture compiles the real setup/LiveChannel.swift with
-D HAEJO_LIVE_CHANNEL_TESTING and drives it with synthetic fake child scripts
written into a temporary directory. No launcher, helper, GUI, accessibility,
microphone or permission is touched, and nothing is scrolled anywhere.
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
FIXTURE = ROOT / 'tests/fixtures/live_scroll_channel.swift'


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


COMMON = r'''
import json, os, sys
ARGS = sys.argv[1:]
EPOCH = ARGS[4] if len(ARGS) == 5 else '0' * 32
TOKEN = 'b' * 32
CARD = dict(state='confirm', reason='awaiting_scroll_confirmation', kind='scroll', token=TOKEN, direction='down',
            scroll_from=420, scroll_to=520, window_frame=[0, 25, 1280, 875], target_frame=[0, 77, 1280, 823])
VERIFIED = dict(state='verified', reason='scroll_matched', kind='scroll', direction='down',
                scroll_from=420, scroll_to=520)
AMOUNT_CARD = dict(state='confirm', reason='ready_to_set', kind='set_amount', token=TOKEN, label='x', amount=5,
                   previous=4, row=1, window_frame=[0, 0, 800, 600], target_frame=[10, 20, 120, 30])
_buf = b''
def send(fields):
    fields = dict(fields)
    fields.setdefault('epoch', EPOCH)
    sys.stdout.write(json.dumps(fields) + '\n'); sys.stdout.flush()
def messages():
    global _buf
    while True:
        while b'\n' not in _buf:
            chunk = os.read(0, 65536)
            if not chunk:
                return
            _buf += chunk
        raw, _buf = _buf.split(b'\n', 1)
        yield json.loads(raw)
def serve(card, outcome):
    """Card on the final; on the exact confirm, the outcome (or a fault marker)."""
    for msg in messages():
        if msg['type'] == 'final':
            send(card)
        elif msg['type'] == 'confirm':
            if set(msg) != {'epoch', 'type', 'token'} or msg['token'] != TOKEN:
                send(dict(state='error', reason='fake_token'))
            elif outcome is not None:
                send(outcome)
'''

SCRIPTS = {
    'scroll_happy': "serve(CARD, VERIFIED)\n",
    'scroll_unknown': "serve(CARD, dict(state='unknown', reason='dispatch_unknown', kind='scroll'))\n",
    'scroll_bare_unknown': "serve(CARD, dict(state='unknown', reason='dispatch_unknown'))\n",
    'scroll_refused': "serve(CARD, dict(state='error', reason='target_changed', kind='scroll'))\n",
    'scroll_dispatched': "serve(CARD, dict(state='dispatched', reason='click_delivered_unverified', kind='scroll'))\n",
    'scroll_bare_dispatched': "serve(CARD, dict(state='dispatched', reason='click_delivered_unverified'))\n",
    'scroll_bare_verified': "serve(CARD, dict(state='verified', reason='scroll_matched'))\n",
    'scroll_cross_verified': "serve(CARD, dict(state='verified', reason='readback_matched', kind='set_amount', amount=5))\n",
    'amount_cross_verified': "serve(AMOUNT_CARD, VERIFIED)\n",
    'scroll_other_move': "serve(CARD, dict(VERIFIED, direction='bottom', scroll_to=1000))\n",
    'scroll_other_from': "serve(CARD, dict(VERIFIED, scroll_from=430, scroll_to=530))\n",
    'scroll_card_cross_error': "for m in messages():\n    send(CARD)\n"
                               "    send(dict(state='error', reason='late', kind='set_amount'))\n",
    'scroll_second_card': "for m in messages():\n    send(CARD)\n    send(CARD)\n",
    'scroll_early_verified': "for m in messages():\n    send(VERIFIED)\n",
    'scroll_bad_card': "serve(dict(CARD, amount=520), VERIFIED)\n",
    'scroll_card_before_final': "send(CARD)\nfor m in messages():\n    pass\n",
    'scroll_held': "for m in messages():\n    send(dict(state='held', reason='already_at_bottom', kind='scroll'))\n",
}


def write_scripts(folder):
    header = f'#!{sys.executable} -I\n' + COMMON
    for name, body in SCRIPTS.items():
        path = folder / name
        path.write_text(header + body)
        path.chmod(stat.S_IRWXU)


class LiveScrollChannelSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_reply_api_is_source_compatible(self):
        for required in ('var reference: String? = nil\n', 'var direction: String? = nil\n',
                         'var scrollFrom: Int? = nil\n', 'var scrollTo: Int? = nil\n',
                         'static func scrollTarget(direction: String, from: Int) -> Int?',
                         'static let scrollMax = 1000', 'static let scrollStep = 100',
                         'reason == "awaiting_scroll_confirmation"', 'reason == "scroll_matched"'):
            self.assertIn(required, self.source)
        # The R2 initializer shape (through `number`) is untouched.
        self.assertIn('LiveReply(state: "error", reason: fault.rawValue, kind: nil, token: nil, label: nil, '
                      'amount: nil,\n                  previous: nil, row: nil, windowFrame: nil, targetFrame: nil, '
                      'number: nil)', self.source)

    def test_requests_carry_no_scroll_field(self):
        start = self.source.index('static func textFrame')
        requests = self.source[start:self.source.index('private struct Refused')]
        for word in ('scroll', 'direction'):
            self.assertNotIn(word, requests)
        argv = self.source[self.source.index('static func arguments'):self.source.index('static func environment')]
        self.assertNotIn('scroll', argv)

    def test_no_new_logging_or_process_paths(self):
        for forbidden in ('print(', 'NSLog', 'os_log', 'Logger(', 'Process(', 'CGEvent', 'AXUIElement'):
            self.assertNotIn(forbidden, self.source)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveScrollChannelWireTests(unittest.TestCase):
    def test_scroll_wire_swift6(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder).resolve()
            build = folder / 'build'
            build.mkdir()
            write_scripts(folder)
            shutil.copy2(SOURCE, build / 'LiveChannel.swift')
            shutil.copy2(SIGNING, build / 'SigningPolicy.swift')
            shutil.copy2(FIXTURE, build / 'main.swift')
            binary = build / 'check'
            argv = ['swiftc', '-D', 'HAEJO_LIVE', '-D', 'HAEJO_LIVE_CHANNEL_TESTING', '-swift-version', '6',
                    'LiveChannel.swift', 'SigningPolicy.swift', 'main.swift', '-o', str(binary)]
            if target():
                argv[1:1] = ['-target', target()]
            built = subprocess.run(argv, cwd=build, capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr)
            self.assertNotIn('warning:', built.stderr)
            env = {key: value for key, value in os.environ.items() if key in ('HOME', 'PATH', 'LANG', 'TMPDIR')}
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=180, env=env)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-scroll-channel-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
