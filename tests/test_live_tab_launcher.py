"""Haejo Live tab watch in the signed launcher, executed headless.

The harness compiles the launcher's OWN live section into a temporary binary
and drives HaejoLiveTabWatch.run over real pipes against a fake in-process
helper (a socketpair). No signed app, helper, Safari, screen, input or
network is involved; nothing is built with build.sh and nothing is signed. A
second build compiles the complete launcher unsigned (temporary staging only)
to prove the new mode fails closed before anything starts.
"""
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'launcher/haejo.swift').read_text()
SWIFTC = ('/Library/Developer/CommandLineTools/usr/bin/swiftc'
          if os.path.exists('/Library/Developer/CommandLineTools/usr/bin/swiftc') else shutil.which('swiftc'))
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
SAFARI, PREVIEW = 'com.apple.Safari', 'com.apple.SafariTechnologyPreview'


def swift_target():
    target = re.search(r'^HAEJO_MACOS_TARGET=([0-9.]+)$', (ROOT / 'signing.sh').read_text(), re.M).group(1)
    return f'{platform.machine()}-apple-macos{target}'


def compile_swift(sources, output):
    command = [SWIFTC, '-target', swift_target()]
    if os.path.isdir(SDK):
        command += ['-sdk', SDK]
    subprocess.run(command + [str(s) for s in sources] + ['-o', str(output)],
                   check=True, capture_output=True, timeout=600)


def section(start, end):
    return SOURCE[SOURCE.index(start):SOURCE.index(end)]


HARNESS = r'''
let args = CommandLine.arguments
func emit(_ value: Any) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .fragmentsAllowed])
    FileHandle.standardOutput.write(data + Data([0x0A]))
}
switch args[1] {
case "classify":
    let cases = try! JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) as! [[String]]
    emit(cases.map { argv -> Any in
        switch HaejoLiveTabWatch.classify(argv) {
        case .other: return "other"
        case .refused: return "refused"
        case .watch(let d):
            return [d.bundle, Int(d.pid), Int(d.windowID), HaejoLiveTabWatch.helperArguments(d)] as [Any]
        }
    })
case "run":
    // args: run <begin> <helper> <lifetime>; env HARNESS_HELPER is the fake
    // helper's script, one character per answer: a byte to send, S to stay
    // silent until EOF, E to close at once, P to send "RY" in one write (a
    // stale answer queued behind R). "nil": connect fails.
    let env = ProcessInfo.processInfo.environment
    let script = Array((env["HARNESS_HELPER"] ?? "").utf8)
    let logPath = env["HARNESS_LOG"]!
    let lock = NSLock()
    @Sendable func record(_ text: String) {
        lock.lock(); defer { lock.unlock() }
        let fd = open(logPath, O_WRONLY | O_APPEND | O_CREAT, 0o600)
        let data = Data((text + "\n").utf8)
        data.withUnsafeBytes { _ = write(fd, $0.baseAddress!, data.count) }
        close(fd)
    }
    let helpers = DispatchGroup()
    let connect: @Sendable () -> Int32? = {
        record("connect")
        if env["HARNESS_HELPER"] == "nil" { return nil }
        var pair: [Int32] = [0, 0]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0 else { return nil }
        let mine = pair[1]
        helpers.enter()
        Thread {
            defer { record("eof"); close(mine); helpers.leave() }
            var step = 0
            while true {
                var byte: UInt8 = 0
                guard read(mine, &byte, 1) == 1 else { return }
                record("got " + String(UnicodeScalar(byte)))
                guard step < script.count else { continue }
                var answer = script[step]; step += 1
                if answer == 0x45 { return }                  // E
                if answer == 0x53 {                           // S
                    while read(mine, &byte, 1) == 1 {}
                    return
                }
                if answer == 0x50 {                           // P
                    var both: [UInt8] = [0x52, 0x59]
                    _ = write(mine, &both, 2)
                    continue
                }
                _ = write(mine, &answer, 1)
            }
        }.start()
        return pair[0]
    }
    let limits = HaejoLiveTabWatch.Limits(begin: Double(args[2])!, helper: Double(args[3])!, lifetime: Double(args[4])!)
    let code = HaejoLiveTabWatch.run(connect: connect, limits: limits)
    if helpers.wait(timeout: .now() + 3) == .timedOut {
        FileHandle.standardError.write(Data("harness: helper connection left open\n".utf8))
        exit(97)
    }
    exit(code)
default:
    exit(2)
}
'''


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class TabWatchHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-tab-')
        base = Path(cls.folder.name)
        main = base / 'main.swift'
        # The same extraction the other live harnesses use: nothing of the
        # UI, the helper launch or the ordinary child is compiled in.
        main.write_text('import Foundation\nimport Darwin\nimport Security\n'
                        'func modelTimeout(_ raw: Any?) -> Double? { 1 }\n'
                        + section('let allowedTypes:', '// MARK: - Socket plumbing')
                        + section('func readJSONLine(', '// MARK: - Environment')
                        + section('// MARK: - Live directive', '// MARK: - End of live directive')
                        + HARNESS)
        cls.binary = base / 'harness'
        compile_swift([main, ROOT / 'SigningPolicy.swift'], cls.binary)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    # -- argv ----------------------------------------------------------------

    def test_argv_is_exact_and_only_safari(self):
        good = ['haejo', 'live-tab-watch', SAFARI, '4242', '77']
        accepted = [good, ['haejo', 'live-tab-watch', PREVIEW, '2', '1'],
                    ['haejo', 'live-tab-watch', SAFARI, str(2**31 - 1), str(2**32 - 1)]]

        def at(index, value):
            out = list(good); out[index] = value; return out
        refused = [
            good[:-1], good + ['x'], ['haejo', 'live-tab-watch'],
            at(2, 'com.apple.safari'), at(2, 'com.google.Chrome'), at(2, 'com.apple.Safari.'),
            at(2, 'com.apple.Safari\n'), at(2, ' com.apple.Safari'), at(2, ''), at(2, 'open330.haejo.app'),
            at(3, '0'), at(3, '042'), at(3, '-1'), at(3, '+1'), at(3, str(2**31)), at(3, '1.0'),
            at(3, ' 1'), at(3, '1\n'), at(3, '１'), at(3, '0x10'),
            at(4, '0'), at(4, '07'), at(4, str(2**32)), at(4, '1\n'), at(4, ''),
            ['haejo', 'live-tab-watch', '--connect', '/tmp/x', SAFARI, '1', '1'],
        ]
        other = [['haejo'], ['haejo', 'live', SAFARI, '1', '1', 'a' * 32], ['haejo', 'LIVE-TAB-WATCH', SAFARI, '1', '1'],
                 ['haejo', ' live-tab-watch', SAFARI, '1', '1'], ['haejo', 'observe', 'live-tab-watch'],
                 ['haejo', '--live-tab-watch', SAFARI, '1', '1']]
        result = subprocess.run([str(self.binary), 'classify'], input=json.dumps(accepted + refused + other).encode(),
                                capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        out = json.loads(result.stdout.splitlines()[0])
        self.assertEqual([SAFARI, 4242, 77, ['--live-tab-watch', SAFARI, '4242', '77']], out[0])
        self.assertEqual([PREVIEW, 2, 1, ['--live-tab-watch', PREVIEW, '2', '1']], out[1])
        self.assertEqual(2**32 - 1, out[2][2])
        self.assertEqual(['refused'] * len(refused), out[3:3 + len(refused)])
        self.assertEqual(['other'] * len(other), out[3 + len(refused):])

    # -- wire ----------------------------------------------------------------

    def start(self, helper, begin=2, answer=2, lifetime=10):
        log = Path(self.folder.name) / f'log-{time.monotonic_ns()}'
        env = {'HARNESS_HELPER': helper, 'HARNESS_LOG': str(log), 'PATH': '/usr/bin:/bin'}
        proc = subprocess.Popen([str(self.binary), 'run', str(begin), str(answer), str(lifetime)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait(),
                                 proc.stdout.close(), proc.stderr.close(),
                                 proc.stdin.closed or proc.stdin.close()))
        return proc, log

    @staticmethod
    def log_of(log):
        return log.read_text().splitlines() if log.exists() else []

    def send(self, proc, data):
        proc.stdin.write(data); proc.stdin.flush()

    def finish(self, proc, close=True, timeout=10):
        if close and not proc.stdin.closed:
            proc.stdin.close()
        code = proc.wait(timeout=timeout)
        return code, proc.stdout.read()

    def converse(self, helper, answer_check=True, **limits):
        """The menu's own lifecycle (setup/LiveChannel.swift LiveSafariWatch):
        its pipe stays OPEN from 'B' through the result of 'C', and is closed
        only after the answer (finish). Closing right after 'C' is a cancel,
        covered separately by test_menu_eof_after_check_is_a_cancel."""
        proc, log = self.start(helper, **limits)
        self.send(proc, b'B')
        first = proc.stdout.read(1)
        if first == b'R' and answer_check:
            self.send(proc, b'C')
            first += proc.stdout.read(1)      # the result, pipe still open
        code, rest = self.finish(proc)
        return code, first + rest, self.log_of(log)

    def test_ready_then_same_changed_or_unavailable(self):
        for script, result in (('RY', b'Y'), ('RN', b'N'), ('RU', b'U')):
            with self.subTest(script=script):
                code, out, log = self.converse(script)
                self.assertEqual((0, b'R' + result), (code, out))
                self.assertEqual(['connect', 'got B', 'got C', 'eof'], log)

    def test_helper_unavailable_ends_after_one_byte(self):
        code, out, log = self.converse('U')
        self.assertEqual((0, b'U'), (code, out))
        self.assertEqual(['connect', 'got B', 'eof'], log)

    def test_unknown_helper_bytes_are_never_reflected(self):
        for script, expected in (('X', b'U'), ('Y', b'U'), ('C', b'U'), ('RX', b'RU'), ('RR', b'RU'), ('RB', b'RU')):
            with self.subTest(script=script):
                code, out, _ = self.converse(script)
                self.assertEqual((0, expected), (code, out))

    def test_helper_silence_eof_or_absence_is_unavailable(self):
        for script, expected in (('S', b'U'), ('E', b'U'), ('RS', b'RU'), ('RE', b'RU'), ('nil', b'U')):
            with self.subTest(script=script):
                proc, log = self.start(script, answer=0.5)
                started = time.monotonic()
                self.send(proc, b'B')
                first = proc.stdout.read(1)
                if first == b'R':
                    self.send(proc, b'C')
                    first += proc.stdout.read(1)  # the result, pipe still open
                code, rest = self.finish(proc)
                self.assertEqual((0, expected), (code, first + rest))
                self.assertLess(time.monotonic() - started, 5)
                if script == 'nil':
                    self.assertEqual(['connect'], self.log_of(log))

    def test_bad_or_missing_begin_starts_nothing(self):
        for data in (b'A', b'C', b'b', b'\n', b''):
            with self.subTest(data=data):
                proc, log = self.start('RY')
                if data:
                    self.send(proc, data)
                code, out = self.finish(proc)
                self.assertEqual((75, b''), (code, out))
                self.assertEqual([], self.log_of(log), 'no helper for a refused start')

    def test_begin_wait_is_bounded(self):
        proc, log = self.start('RY', begin=0.5)
        started = time.monotonic()
        code, out = self.finish(proc, close=False)
        self.assertEqual((75, b''), (code, out))
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual([], self.log_of(log))

    def test_after_ready_only_c_is_forwarded(self):
        for data in (b'B', b'Y', b'c', b'\x00', b''):
            with self.subTest(data=data):
                proc, log = self.start('RY')
                self.send(proc, b'B')
                self.assertEqual(b'R', proc.stdout.read(1))
                if data:
                    self.send(proc, data)
                code, out = self.finish(proc)
                self.assertEqual((75, b''), (code, out))
                self.assertEqual(['connect', 'got B', 'eof'], self.log_of(log))

    def test_check_wait_is_bounded_by_lifetime(self):
        proc, log = self.start('RY', lifetime=1.5)
        started = time.monotonic()
        self.send(proc, b'B')
        self.assertEqual(b'R', proc.stdout.read(1))
        code, out = self.finish(proc, close=False)
        self.assertEqual((75, b''), (code, out))
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual(['connect', 'got B', 'eof'], self.log_of(log))

    def test_menu_leaving_while_helper_thinks_cancels_at_once(self):
        proc, log = self.start('S', answer=30)
        self.send(proc, b'B')
        deadline = time.monotonic() + 5
        while 'got B' not in self.log_of(log) and time.monotonic() < deadline:
            time.sleep(0.02)
        started = time.monotonic()
        code, out = self.finish(proc)
        self.assertEqual((75, b''), (code, out))
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(['connect', 'got B', 'eof'], self.log_of(log))

    def test_menu_eof_after_check_is_a_cancel(self):
        # Distinct from converse(): the menu closes its pipe after 'C' while
        # the helper is still thinking. That is the menu cancelling (it stops
        # the child in finish), so no result byte follows 'R', at once.
        proc, log = self.start('RS', answer=30)
        self.send(proc, b'B')
        self.assertEqual(b'R', proc.stdout.read(1))
        self.send(proc, b'C')
        deadline = time.monotonic() + 5
        while 'got C' not in self.log_of(log) and time.monotonic() < deadline:
            time.sleep(0.02)
        started = time.monotonic()
        code, rest = self.finish(proc)
        self.assertEqual((75, b''), (code, rest))
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(['connect', 'got B', 'got C', 'eof'], self.log_of(log))

    def test_open_menu_through_the_answer_gets_the_result(self):
        # The same helper as above, but the menu keeps its pipe open as
        # production does: the helper's silence becomes 'U' after the answer
        # wait, with exit 0 — so EOF and an open pipe are told apart.
        code, out, log = self.converse('RS', answer=0.5)
        self.assertEqual((0, b'RU'), (code, out))
        self.assertEqual(['connect', 'got B', 'got C', 'eof'], log)

    def test_stale_helper_byte_is_never_the_answer(self):
        # 'R' and 'Y' in one write: the 'Y' was not an answer to a 'C' that was
        # never asked, so it is never relayed and 'C' is not forwarded.
        code, out, log = self.converse('P')
        self.assertEqual((0, b'RU'), (code, out))
        self.assertEqual(['connect', 'got B', 'eof'], log)

    def test_pipelined_check_before_ready_is_refused(self):
        proc, log = self.start('RY')
        self.send(proc, b'BC')
        code, out = self.finish(proc, close=False)
        self.assertEqual((75, b''), (code, out))
        self.assertNotIn('got C', self.log_of(log))

    def test_stop_signal_while_waiting_for_check(self):
        proc, log = self.start('RY')
        self.send(proc, b'B')
        self.assertEqual(b'R', proc.stdout.read(1))
        started = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        code, out = self.finish(proc, close=False)
        self.assertEqual((75, b''), (code, out))
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(['connect', 'got B', 'eof'], self.log_of(log))

    def test_closed_menu_output_does_not_kill_the_relay(self):
        proc, log = self.start('RY')
        proc.stdout.close()
        self.send(proc, b'B')
        code = proc.wait(timeout=10)
        self.assertEqual(75, code, 'SIGPIPE is ignored; the failed write ends the run')
        self.assertIn('eof', self.log_of(log))


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class UnsignedLauncherRefusesTabWatch(unittest.TestCase):
    """The complete launcher, compiled but never signed: nothing starts."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-tab-full-')
        base = Path(cls.folder.name)
        (base / 'launcher').mkdir()
        (base / '.venv/bin').mkdir(parents=True)
        cls.marker = base / 'python-started'
        python = base / '.venv/bin/python'
        python.write_text('#!/bin/sh\n: > "' + str(cls.marker) + '"\n')
        python.chmod(0o700)
        main = base / 'main.swift'
        main.write_text(SOURCE)
        cls.launcher = base / 'launcher/haejo'
        compile_swift([main, ROOT / 'SigningPolicy.swift', ROOT / 'HelperModeProtocol.swift',
                       ROOT / 'RuntimeStatus.swift', ROOT / 'launcher/HelperModeClient.swift'], cls.launcher)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def run_launcher(self, *args, stdin=subprocess.PIPE):
        result = subprocess.run([str(self.launcher), *args], stdin=stdin, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=30)
        self.assertFalse(self.marker.exists(), 'Python must not start')
        return result.returncode, result.stdout, result.stderr.decode()

    def test_well_formed_watch_from_an_unsigned_launcher_is_refused(self):
        for bundle in (SAFARI, PREVIEW):
            with self.subTest(bundle=bundle):
                self.assertEqual((77, b'', 'haejo: live refused (live_launcher_unsigned)\n'),
                                 self.run_launcher('live-tab-watch', bundle, '4242', '77'))

    def test_stdio_is_checked_before_signatures(self):
        self.assertEqual((77, b'', 'haejo: live refused (live_stdio_not_pipe)\n'),
                         self.run_launcher('live-tab-watch', SAFARI, '4242', '77', stdin=subprocess.DEVNULL))

    def test_malformed_or_forged_watch_is_refused_without_echo(self):
        for args in (('live-tab-watch',), ('live-tab-watch', SAFARI, '4242'),
                     ('live-tab-watch', SAFARI, '4242', '77', '--connect'),
                     ('live-tab-watch', 'com.google.Chrome', '4242', '77'),
                     ('live-tab-watch', SAFARI, '0', '77'), ('live-tab-watch', SAFARI, '4242', '077'),
                     ('live-tab-watch', SAFARI, str(os.getpid()), '77'), ('live-tab-watch', SAFARI, '1', '77')):
            with self.subTest(args=args):
                self.assertEqual((64, b'', 'haejo: live refused (live_tab_arguments_refused)\n'),
                                 self.run_launcher(*args))

    def test_ordinary_and_live_paths_are_unchanged(self):
        for args in (('version',), ('observe', 'live-tab-watch'), ('--live-tab-watch', SAFARI, '1', '1')):
            with self.subTest(args=args):
                code, _, err = self.run_launcher(*args)
                self.assertNotIn('live refused', err)
                self.assertEqual(78, code, 'an unsigned launcher stops at its own signature check, as before')
        self.assertEqual((77, b'', 'haejo: live refused (live_launcher_unsigned)\n'),
                         self.run_launcher('live', SAFARI, '4242', '77', 'a' * 32))


class TabWatchSourceShape(unittest.TestCase):
    def test_menu_keeps_its_pipe_open_through_the_answer(self):
        # The wire harness's converse() mirrors this: after 'C' the menu waits
        # in .answering with the child's pipes open; they close only in
        # finish (result, refusal, deadline or stop), so the launcher may take
        # EOF during the answer as a cancel without losing real results.
        channel = (ROOT / 'setup/LiveChannel.swift').read_text()
        watch = channel[channel.index('private final class LiveSafariWatch {'):]
        send = watch[watch.index('    private func sendCheck() {'):watch.index('    private func received(')]
        self.assertIn('child.write(Data([Byte.check]))', send)
        self.assertIn('self.phase = .answering', send)
        for absent in ('close(', 'stop(', 'closeInput', 'closeWrite'):
            self.assertNotIn(absent, send)
        finish = watch[watch.index('    func finish(_ result: Bool) {'):watch.index('    private func launched(')]
        self.assertIn('child?.stop(immediate: true)', finish)
        received = watch[watch.index('    private func received('):watch.index('    private enum Deadline')]
        self.assertIn('case (.answering, Byte.same):', received)
        # And the launcher never relays a helper byte that predates a request.
        run = section('    static func run(connect:', '// MARK: - End of live directive')
        ask = run[run.index('func ask('):]
        self.assertLess(ask.index('poll(&early, 1, 0) != 0 { return unavailable }'),
                        ask.index('guard writeByte(helper, request)'))

    def test_helper_arguments_follow_connect_only_for_the_watch(self):
        launch = section('@Sendable func launchHelper()', '/// Is the process on the other end')
        connect = launch.index('configuration.arguments = ["--connect", rendezvousPath]')
        added = launch.index('if let liveTabWatch { configuration.arguments += HaejoLiveTabWatch.helperArguments(liveTabWatch) }')
        self.assertLess(connect, added)
        self.assertEqual(2, launch.count('configuration.arguments'))

    def test_watch_is_admitted_first_and_dispatched_without_python(self):
        watch = SOURCE.index('let liveTabWatch = HaejoLiveTabWatch.admitOrExit(CommandLine.arguments)')
        live = SOURCE.index('let liveDirective = HaejoLive.admitOrExit(CommandLine.arguments)')
        self.assertLess(watch, live)
        self.assertLess(live, SOURCE.index('guard FileManager.default.isExecutableFile(atPath: python.path)'))
        self.assertLess(watch, SOURCE.index('let runDir = String(cString: dirC)'))
        start = SOURCE.index('if liveTabWatch != nil {')
        self.assertLess(SOURCE.index('if let liveDirective {'), start)
        block = SOURCE[start:SOURCE.index('// MARK: - Child on an inherited socket')]
        self.assertIn('HaejoLiveTabWatch.run(connect: { startHelper() }', block)
        self.assertIn('exit(code)', block)
        for absent in ('startSelectedHelper', 'python', 'posix_spawn', 'HaejoLive.run('):
            self.assertNotIn(absent, block)
        watch_type = section('enum HaejoLiveTabWatch {', '// MARK: - End of live directive')
        for absent in ('NSLog', 'print(', 'posix_spawn', 'Process(', 'NSWorkspace', 'JSONSerialization'):
            self.assertNotIn(absent, watch_type)
        admission = section('    static func admitOrExit(_ argv: [String]) -> Directive? {\n        switch classify(argv) {\n        case .other',
                            '    /// Set once a stop arrived')
        self.assertLess(admission.index('pipesProblem()'), admission.index('parentProblem('))
        self.assertLess(admission.index('parentProblem('), admission.index('StopLatch.shared.arm()'))


if __name__ == '__main__':
    unittest.main()
