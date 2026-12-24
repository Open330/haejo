"""Haejo Live: a final that is only a stop word ends locally, before any new process.

The Swift fixture tests/fixtures/live_fast_stop.swift is compiled with the real
setup/LiveController.swift, once against a recording channel and once against
the real setup/LiveChannel.swift (testing build) whose child is a synthetic,
never-answering script in a temporary directory. The menu's stop words are
checked against haejo/live_intent.py's own classifier. No window, app
activation, microphone, AX, launcher, helper or network is used.
"""
from pathlib import Path
import base64
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / 'setup/LiveController.swift'
CHANNEL = ROOT / 'setup/LiveChannel.swift'
FIXTURE = ROOT / 'tests/fixtures/live_fast_stop.swift'
SWIFTC = shutil.which('swiftc')
sys.path.insert(0, str(ROOT))

from haejo import live_intent  # noqa: E402


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return ['-target', f'arm64-apple-macos{found.group(1)}'] if found else []


def body(source, signature):
    """The braces-balanced body that follows `signature`."""
    start = source.index(signature)
    opening = source.index('{', start)
    depth = 0
    for index in range(opening, len(source)):
        depth += {'{': 1, '}': -1}.get(source[index], 0)
        if depth == 0:
            return source[opening:index + 1]
    raise AssertionError('unbalanced ' + signature)


def build(folder, *flags, wire=False):
    folder = Path(folder)
    shutil.copy2(CONTROLLER, folder / 'LiveController.swift')
    shutil.copy2(FIXTURE, folder / 'main.swift')
    shutil.copy2(ROOT / 'RuntimeStatus.swift', folder / 'RuntimeStatus.swift')
    sources = ['LiveController.swift', 'RuntimeStatus.swift']
    if wire:
        shutil.copy2(CHANNEL, folder / 'LiveChannel.swift')
        shutil.copy2(ROOT / 'SigningPolicy.swift', folder / 'SigningPolicy.swift')
        sources += ['LiveChannel.swift', 'SigningPolicy.swift']
        flags = (*flags, '-D', 'HAEJO_LIVE', '-D', 'HAEJO_LIVE_CHANNEL_TESTING', '-D', 'FAST_STOP_WIRE')
    binary = folder / 'check'
    built = subprocess.run([SWIFTC, *target(), *flags, *sources, 'main.swift', '-o', str(binary)],
                           cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


class FastStopSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(CONTROLLER.read_text())

    def test_stop_word_is_checked_before_anything_is_ended_or_begun(self):
        submit = body(self.source, 'func submit(_ text: String)')
        self.assertLess(submit.index('LiveText.isExactStop(text)'), submit.index('settleAll()'))
        self.assertLess(submit.index('LiveText.isExactStop(text)'), submit.index('ensureBegun()'))
        speech = body(self.source, 'private func speech(_ event: LiveSpeechEvent, _ current: UInt64)')
        final = speech[speech.index('case .final(let text):'):speech.index('case .unavailable(let reason):')]
        self.assertLess(final.index('LiveText.isExactStop(clean)'), final.index('ensureBegun()'))
        self.assertLess(final.index('LiveText.isExactStop(clean)'), final.index('sendFinal(clean)'))
        partial = speech[speech.index('case .partial(let text):'):speech.index('case .final(let text):')]
        self.assertNotIn('isExactStop', partial)

    def test_local_stop_sends_nothing_and_keeps_warnings(self):
        local = body(self.source, 'private func stopLocally()')
        for forbidden in ('environment.channel.final', 'environment.channel.begin', 'ensureBegun', 'sendFinal',
                          'unresolved = nil', 'HaejoRuntimeStatus', 'DistributedNotificationCenter'):
            self.assertNotIn(forbidden, local)
        self.assertIn('settleAll()', local)
        self.assertIn('notice = sent ? .uncertain : unresolved ?? .stopped', local)

    def test_return_while_awaiting_keeps_ime_and_repeat_defences_first(self):
        command = body(self.source, 'func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector)')
        newline = command[command.index('#selector(NSResponder.insertNewline(_:))'):
                          command.index('#selector(NSResponder.cancelOperation(_:))')]
        marked = newline.index('textView.hasMarkedText()')
        repeat = newline.index('isARepeat')
        stop = newline.index('if LiveText.isExactStop(field.stringValue) {')
        self.assertLess(marked, repeat)
        self.assertLess(repeat, stop)
        word = body(newline, 'if LiveText.isExactStop(field.stringValue)')
        self.assertIn('session?.submit(word)', word)
        self.assertNotIn('awaitingResult', word)
        # Any other draft is still kept in the field while the result is awaited.
        self.assertLess(stop, newline.index('if awaitingResult { return true }'))
        self.assertLess(newline.index('if awaitingResult { return true }'), newline.index('session?.submit(text)'))
        # The session decides first, before it ends or begins anything.
        submit = body(self.source, 'func submit(_ text: String)')
        self.assertTrue(submit.lstrip('{ \n').startswith('if LiveText.isExactStop(text) { return stopLocally() }'),
                        submit[:200])

    def test_runtime_stop_labels(self):
        receive = body(self.source, 'private func receive(_ reply: LiveReply, _ current: UInt64)')
        self.assertIn('finish(reply.reason == "user_stop" ? .stopped : .stoppedByRuntime, keepHighlight: false)', receive)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class FastStopSessionTests(unittest.TestCase):
    def run_checks(self, *flags):
        with tempfile.TemporaryDirectory() as folder:
            binary, built = build(folder, *flags)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-fast-stop-pass', result.stdout)

    def test_session_swift6(self):
        self.run_checks('-swift-version', '6')

    def test_session_swift5(self):
        self.run_checks('-swift-version', '5')


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class FastStopParityTests(unittest.TestCase):
    """The menu stops locally only where the runtime would have said stop."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.binary, built = build(cls.folder.name, '-swift-version', '6')
        if built.returncode != 0:
            cls.folder.cleanup()
            raise AssertionError(built.stderr[-4000:])

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def swift(self, texts):
        lines = '\n'.join(base64.b64encode(text.encode()).decode() for text in texts) + '\n'
        result = subprocess.run([str(self.binary), '--classify'], input=lines, capture_output=True, text=True,
                                timeout=60)
        self.assertEqual(0, result.returncode, result.stderr)
        answers = result.stdout.split()
        self.assertEqual(len(texts), len(answers))
        return dict(zip(texts, (answer == '1' for answer in answers)))

    def test_same_words_as_the_runtime(self):
        result = subprocess.run([str(self.binary), '--words'], capture_output=True, text=True, timeout=60)
        self.assertEqual(set(live_intent._STOP), set(result.stdout.split()))

    @staticmethod
    def variants(word):
        fullwidth = ''.join(chr(ord(c) + 0xFEE0) if c.isascii() and c.isalpha() else c for c in word)
        out = {word, f'  {word} ', f' {word} ', word + '.', word + '!', word + '!!', word + '…', word + '！',
               unicodedata.normalize('NFD', word), ' '.join(word), word.upper(), word.title(), fullwidth,
               word + '?', f'"{word}"', f'‘{word}’', word + '~', word + ',', word + '。', '아니 ' + word,
               word + ' 해', word + '요요', word + ' 그리고 다시', '하지 마 ' + word, word + ' 하지 마',
               word + '​', word + '\t'}
        return sorted(out)

    def test_swift_never_stops_what_the_runtime_would_not(self):
        texts = [text for word in sorted(live_intent._STOP) for text in self.variants(word)]
        texts += ['취소', '취소해', '멈추지 마', '그만하지 마', '중단하지 마', '5만 원으로 바꿔 아니 멈춰', '멈춰 줘요',
                  '그만 멈춰', 'stop it', '스톱 스톱', '멈', '줘', '', ' ', '...', '3번째 줄 금액 15000원으로 바꿔 줘']
        swift = self.swift(texts)
        wrong = [text for text, stops in swift.items()
                 if stops and live_intent.classify(text, final=True).kind != 'stop']
        self.assertEqual([], wrong)
        for word in live_intent._STOP:
            for form in (word, f' {word} ', word + '.', unicodedata.normalize('NFD', word), ' '.join(word)):
                self.assertTrue(swift[form], form)
        for text in ('멈춰?', '"멈춰"', '취소', '멈추지 마', '5만 원으로 바꿔 아니 멈춰', '멈춰~', '멈춰,'):
            self.assertFalse(swift[text], text)


CHILD = r'''
import json, os, signal
M = __MARKERS__
pid = os.getpid()
open(os.path.join(M, 'start-%d' % pid), 'w').close()
def end(*_):
    open(os.path.join(M, 'end-%d' % pid), 'w').close()
    os._exit(0)
signal.signal(signal.SIGTERM, end)
buf, n = b'', 0
while True:
    chunk = os.read(0, 65536)
    if not chunk:
        end()
    buf += chunk
    while b'\n' in buf:
        line, buf = buf.split(b'\n', 1)
        n += 1
        temp = os.path.join(M, '.tmp-%d-%d' % (pid, n))
        with open(temp, 'w') as handle:
            handle.write(str(json.loads(line).get('type')))
        os.rename(temp, os.path.join(M, 'frame-%d-%04d' % (pid, n)))
'''


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class FastStopWireTests(unittest.TestCase):
    """The real channel: a slow final is held by a child that never answers."""

    def test_local_stop_over_the_real_channel(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            markers = folder / 'markers'
            markers.mkdir()
            child = folder / 'slow_child'
            child.write_text(f'#!{sys.executable} -I\n' + CHILD.replace('__MARKERS__', repr(str(markers))))
            child.chmod(stat.S_IRWXU)
            binary, built = build(folder, '-swift-version', '6', wire=True)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=180,
                                    env={'PATH': '/usr/bin:/bin', 'HOME': str(folder), 'TMPDIR': str(folder)})
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-fast-stop-wire-pass', result.stdout)
            metrics = [line for line in result.stdout.splitlines() if line.startswith('metric ')]
            self.assertEqual(11, len(metrics), result.stdout)
            sys.stderr.write('\n' + '\n'.join(metrics) + '\n')


if __name__ == '__main__':
    unittest.main()
