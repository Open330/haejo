"""Haejo Live UI channel: a stop already in the pipe survives a failed write.

The real setup/LiveChannel.swift is compiled with
-D HAEJO_LIVE_CHANNEL_TESTING and driven by synthetic fake children in a
temporary directory. Each child closes its stdin and writes its replies while
the main loop is held, so the final always meets a pipe nobody reads. No
launcher, helper, GUI, microphone or permission is touched.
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


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return ['-target', f'arm64-apple-macos{found.group(1)}'] if found else []


COMMON = r"""
import json, os, sys, time
BASE, EPOCH = sys.argv[0], sys.argv[5]
def send(state, reason):
    os.write(1, (json.dumps(dict(epoch=EPOCH, state=state, reason=reason)) + '\n').encode())
def ready():
    open(BASE + '.ready', 'w').close()
send('preview', 'listening')
while not os.path.exists(BASE + '.go'):
    time.sleep(0.01)
os.close(0)
"""

SCRIPTS = {
    'stopped': "send('stopped', 'user_stop')\nready()\ntime.sleep(60)\n",
    'error_exit': "send('error', 'observe_failed')\nready()\n",
    'skips': "send('preview', 'late')\nsend('held', 'late')\nsend('dispatched', 'late')\n"
             "send('stopped', 'user_stop')\nready()\ntime.sleep(60)\n",
    'chatty': "ready()\nwhile True:\n    send('preview', 'late')\n    time.sleep(0.05)\n",
    'cancelled': "send('stopped', 'user_stop')\nready()\ntime.sleep(60)\n",
}

MAIN = r"""
import CoreGraphics
import Foundation

nonisolated(unsafe) var failures = 0  // main-thread fixture
func check(_ condition: @autoclosure () -> Bool, _ message: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(message)") }
}

let directory = CommandLine.arguments[1]
let timing = LiveChannelTiming(entry: 5, result: 4, card: 1, total: 9, closeGrace: 0.5, killGrace: 0.3)

@MainActor func spin(_ seconds: Double, until done: () -> Bool = { false }) {
    let end = Date().addingTimeInterval(seconds)
    while Date() < end && !done() { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.01)) }
}

@MainActor final class Recorder {
    var replies: [LiveReply] = []
    var states: [String] { replies.map { "\($0.state)/\($0.reason)" } }
}

/// Returns right after a final whose write failed, before the main loop runs again.
@MainActor func brokenFinal(_ script: String) -> (LiveChannel, Recorder) {
    let path = LiveChannelLaunch.realPath(directory + "/" + script) ?? "/nonexistent"
    let trust = LiveChannelTrust(resolve: { .success(path) },
                                 verify: { pid, _ in LiveChannelLaunch.executablePath(pid) != nil })
    let channel = LiveChannel(testingTrust: trust, timing: timing)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    spin(4) { !log.replies.isEmpty }
    check(log.states == ["preview/listening"], "\(script): started \(log.states)")
    log.replies = []
    _ = FileManager.default.createFile(atPath: path + ".go", contents: nil)
    let end = Date().addingTimeInterval(3)
    while !FileManager.default.fileExists(atPath: path + ".ready") && Date() < end { usleep(5_000) }
    check(FileManager.default.fileExists(atPath: path + ".ready"), "\(script): child closed its stdin")
    channel.final("first")
    check(channel.testingEpoch != nil && log.replies.isEmpty, "\(script): drains first \(log.states)")
    check(channel.testingOutboxCount == 0, "\(script): nothing left to write")
    return (channel, log)
}

MainActor.assumeIsolated {
    for (script, expected) in [("stopped", "stopped/user_stop"), ("error_exit", "error/observe_failed"),
                               ("skips", "stopped/user_stop")] {
        let (channel, log) = brokenFinal(script)
        channel.partial("late")
        channel.final("second")  // ignored: no second_final, no write
        channel.confirm(token: String(repeating: "b", count: 32))
        check(log.replies.isEmpty && channel.testingOutboxCount == 0, "\(script): later input ignored")
        spin(3) { !log.replies.isEmpty }
        spin(0.8)  // past closeGrace: the bound adds no second reply
        check(log.states == [expected], "\(script): \(log.states)")
        check(channel.testingEpoch == nil, "\(script): ended")
    }

    // No ending in the pipe: closeGrace bounds it, however much the child talks.
    let (chatty, log) = brokenFinal("chatty")
    let started = Date()
    spin(3) { !log.replies.isEmpty }
    let elapsed = Date().timeIntervalSince(started)
    check(log.states == ["error/channel_closed"], "chatty: \(log.states)")
    check(elapsed > 0.3 && elapsed < 2, "chatty: bounded by closeGrace \(elapsed)")
    check(chatty.testingEpoch == nil, "chatty: ended")

    let (cancelled, silent) = brokenFinal("cancelled")
    cancelled.cancel()
    check(cancelled.testingEpoch == nil, "cancel ends a drain at once")
    spin(0.8)
    check(silent.replies.isEmpty, "cancel stays silent \(silent.states)")

    spin(4) { LiveChannelChild.unreaped.isEmpty }
    check(LiveChannelChild.unreaped.isEmpty, "every fake child reaped")
}
if failures == 0 { print("live-r10-stop-pass") } else { print("failures: \(failures)"); exit(1) }
"""


class LiveR10StopSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())

    def between(self, start, end):
        first = self.source.index(start)
        return self.source[first:self.source.index(end, first)]

    def test_drain_closes_input_and_never_rearms(self):
        drain = self.between('private func drain(', 'private static let decisiveAfterFinal')
        for required in ('session.outbox.clear()', 'child.closeInput()', '.now() + timing.closeGrace',
                         'self.fail(session, .channelClosed)'):
            self.assertIn(required, drain)
        for forbidden in ('arm(', 'phase', 'flush('):
            self.assertNotIn(forbidden, drain)

    def test_no_input_or_recheck_result_while_draining(self):
        for start, end in (('func partial(_ text: String)', 'func final('),
                           ('func final(_ text: String)', 'func confirm('),
                           ('func confirm(token: String)', 'let trust = self.trust')):
            self.assertIn('!session.draining', self.between(start, end))
        recheck = self.between('let trusted = trust.verify(pid, path)', 'func cancel()')
        self.assertLess(recheck.index('!session.draining'),
                        recheck.index('guard trusted else { self.fail(session, .launcherUntrusted); return }'))


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveR10StopWireTests(unittest.TestCase):
    def test_failed_write_keeps_the_ending_already_sent(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder).resolve()
            build = folder / 'build'
            build.mkdir()
            for name, body in SCRIPTS.items():
                path = folder / name
                path.write_text(f'#!{sys.executable} -I\n' + COMMON + body)
                path.chmod(stat.S_IRWXU)
            shutil.copy2(SOURCE, build / 'LiveChannel.swift')
            shutil.copy2(SIGNING, build / 'SigningPolicy.swift')
            (build / 'main.swift').write_text(MAIN)
            binary = build / 'check'
            built = subprocess.run(['swiftc', *target(), '-D', 'HAEJO_LIVE', '-D', 'HAEJO_LIVE_CHANNEL_TESTING',
                                    '-swift-version', '6', 'LiveChannel.swift', 'SigningPolicy.swift', 'main.swift',
                                    '-o', str(binary)], cwd=build, capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr)
            self.assertNotIn('warning:', built.stderr)
            env = {key: value for key, value in os.environ.items() if key in ('HOME', 'PATH', 'LANG', 'TMPDIR')}
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=120, env=env)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-r10-stop-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
