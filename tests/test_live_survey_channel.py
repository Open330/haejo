"""Haejo Live UI channel: the read-only screen survey reply wire.

The fixture compiles the real setup/LiveChannel.swift with
-D HAEJO_LIVE_CHANNEL_TESTING and drives it with synthetic fake child scripts
written into a temporary directory. No launcher, helper, GUI, accessibility,
microphone or permission is touched, and no screen is read.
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
FIXTURE = ROOT / 'tests/fixtures/live_survey_channel.swift'


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


COMMON = r'''
import json, os, sys, time
ARGS = sys.argv[1:]
EPOCH = ARGS[4] if len(ARGS) == 5 else '0' * 32
TOKEN = 'b' * 32
COUNTS = dict(button=5, link=2, search=1, text=3, checkbox=0, radio=0, popup=1)
COUNTED = dict(state='surveyed', reason='survey_counted', kind='survey', counts=COUNTS,
               ordered=['button', 'link', 'search', 'text', 'popup'], window_frame=[0, 25, 1280, 875])
MARKED = dict(COUNTED, reason='survey_marked', mark_kind='button',
              marks=[[1, 40, 120, 80, 24], [3, 130, 120, 80, 24], [5, 40, 300, 96, 24]])
SCROLL_CARD = dict(state='confirm', reason='awaiting_scroll_confirmation', kind='scroll', token=TOKEN,
                   direction='down', scroll_from=420, scroll_to=520, window_frame=[0, 25, 1280, 875],
                   target_frame=[0, 77, 1280, 823])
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
def on_final(*replies):
    for msg in messages():
        if msg['type'] == 'final':
            for reply in replies:
                send(reply)
def on_final_raw(line):
    for msg in messages():
        if msg['type'] == 'final':
            sys.stdout.write(line() + '\n'); sys.stdout.flush()
'''

SCRIPTS = {
    'survey_counted': "on_final(COUNTED)\n",
    'survey_marked': "on_final(MARKED, dict(state='preview', reason='late'), COUNTED,"
                     " dict(state='error', reason='late'))\n",
    'survey_held': "on_final(dict(state='held', reason='survey_order_unclear', kind='survey'))\n",
    'survey_before_final': "send(COUNTED)\nfor m in messages():\n    pass\n",
    'survey_while_card': "on_final(SCROLL_CARD, COUNTED)\n",
    'survey_after_press': "for m in messages():\n    if m['type'] == 'final':\n        send(SCROLL_CARD)\n"
                          "    elif m['type'] == 'confirm':\n        send(COUNTED)\n",
    'survey_held_while_card': "on_final(SCROLL_CARD, dict(state='held', reason='survey_none', kind='survey'))\n",
    'survey_bad': "on_final(dict(MARKED, marks=[[1, 40, 120, 80, 24], [2, 60, 130, 80, 24]]))\n",
    'survey_leak': "on_final(dict(state='located', reason='target_located', kind='locate', counts=COUNTS))\n",
    # A whole survey line past the 16 KiB reply bound (JSON whitespace pads it).
    'survey_oversize': "on_final_raw(lambda: '{' + ' ' * (16 * 1024) + json.dumps(dict(COUNTED, epoch=EPOCH))[1:])\n",
    # An integral double in the window: JSON 1.0, never a genuine integer.
    'survey_float_window': "on_final(dict(COUNTED, window_frame=[1.0, 25, 1280, 875]))\n",
    'survey_slow':"for m in messages():\n    if m['type'] == 'final':\n        time.sleep(0.6)\n        send(COUNTED)\n",
}


def write_scripts(folder):
    header = f'#!{sys.executable} -I\n' + COMMON
    for name, body in SCRIPTS.items():
        path = folder / name
        path.write_text(header + body)
        path.chmod(stat.S_IRWXU)


class LiveSurveyChannelSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_reply_api_is_source_compatible(self):
        for required in ('var surveyCounts: [String: Int]? = nil\n', 'var surveyOrdered: [String]? = nil\n',
                         'var markKind: String? = nil\n', 'var marks: [[Int]]? = nil\n',
                         'let windowFrame: CGRect?\n', 'var scrollTo: Int? = nil\n',
                         'static let surveyRoles = ["button", "link", "search", "text", "checkbox", "radio", "popup"]',
                         'static let maxReplyBytes = 16 * 1024', 'static let surveyMaxMarks = 12',
                         'static let surveyMaxCount = 200', 'static let surveyMinSide = 4'):
            self.assertIn(required, self.source)

    def test_requests_carry_no_survey_field(self):
        requests = self.source[self.source.index('static func textFrame'):self.source.index('private struct Refused')]
        for word in ('survey', 'marks', 'counts', 'ordered'):
            self.assertNotIn(word, requests)

    def test_survey_is_never_an_outcome_of_a_card(self):
        for name in ('whileCard', 'afterPress'):
            found = re.search(r'static let ' + name + r': Set<String> = \[([^\]]*)\]', self.source)
            self.assertIsNotNone(found)
            self.assertNotIn('surveyed', found.group(1))

    def test_survey_window_is_read_as_integers(self):
        branch = self.source[self.source.index('if state == "surveyed" || kind == "survey"'):
                             self.source.index('var direction: String?, scrollFrom')]
        self.assertIn('try integerFrame(dict["window_frame"])', branch)
        self.assertNotIn('frame(dict["window_frame"])', branch.replace('integerFrame(dict["window_frame"])', ''))
        reader = self.source[self.source.index('private static func integerFrame'):
                             self.source.index('private static func frame(')]
        for bound in ('integer(array[0], -1_000_000...1_000_000)', 'integer(array[1], -1_000_000...1_000_000)',
                      'integer(array[2], 1...100_000)', 'integer(array[3], 1...100_000)', 'array.count == 4'):
            self.assertIn(bound, reader)

    def test_no_new_logging_or_process_paths(self):
        for forbidden in ('print(', 'NSLog', 'os_log', 'Logger(', 'Process(', 'CGEvent', 'AXUIElement'):
            self.assertNotIn(forbidden, self.source)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveSurveyChannelWireTests(unittest.TestCase):
    def test_survey_wire_swift6(self):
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
            # subprocess.run kills the fixture on timeout; its fake children end on stdin EOF.
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=120, env=env)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-survey-channel-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
