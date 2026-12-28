"""Haejo Live Safari tab monitor: one-shot signed launcher bridge.

The fixture compiles the real setup/LiveChannel.swift with
-D HAEJO_LIVE_SAFARI_MONITOR_TESTING under Swift 6 and drives LiveSafariMonitor
against synthetic fake child scripts in a temporary directory. No launcher,
Safari, helper, GUI, microphone, network or permission is touched. A separate
production compile (without the testing flag) proves an unsigned launcher is
refused before it runs.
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
FIXTURE = ROOT / 'tests/fixtures/live_safari_monitor.swift'


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def monitor_section():
    source = code(SOURCE.read_text())
    return source[source.index('final class LiveSafariMonitor'):]


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


COMMON = r'''
import os, select, signal, sys, time
ARGS = sys.argv[1:]
MARKERS = __MARKERS__
def mark(name):
    open(os.path.join(MARKERS, name), 'w').close()
def get(timeout=None):
    if timeout is not None and not select.select([0], [], [], timeout)[0]:
        return None
    return os.read(0, 1)
def put(data):
    os.write(1, data)
def drain():
    while os.read(0, 1):
        pass
def ready():
    if ARGS != ['live-tab-watch', 'com.apple.Safari', '4242', '77'] or get() != b'B':
        put(b'U'); drain(); sys.exit(0)
'''

SCRIPTS = {
    'happy': r'''
signal.signal(signal.SIGTERM, signal.SIG_IGN)
problems = []
allowed = {'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', '__CF_USER_TEXT_ENCODING'}
if not set(os.environ) <= allowed or os.environ.get('PATH') != '/usr/bin:/bin:/usr/sbin:/sbin':
    problems.append('env')
if os.getcwd() != '/':
    problems.append('cwd')
if len([fd for fd in map(int, os.listdir('/dev/fd')) if fd > 2]) > 1:
    problems.append('fds')
if os.fstat(2).st_rdev != os.stat('/dev/null').st_rdev:
    problems.append('stderr')
if problems:
    mark('happy_bad'); put(b'U'); drain(); sys.exit(0)
ready()
if get(timeout=0.15) is not None:
    mark('happy_bad'); put(b'U'); drain(); sys.exit(0)
put(b'R')
if get() != b'C':
    sys.exit(0)
put(b'Y')
if get() == b'':
    mark('happy_clean')
''',
    'slow_ready': "ready()\ntime.sleep(0.4)\nput(b'R')\nif get() == b'C':\n    put(b'Y')\ndrain()\n",
    'eof_after_y': "ready()\nput(b'R')\nif get() == b'C':\n    put(b'Y')\n",
    'changed': "ready()\nput(b'R')\nif get() == b'C':\n    put(b'N')\ndrain()\n",
    'unavailable_ready': "ready()\nput(b'U')\ndrain()\n",
    'unavailable_check': "ready()\nput(b'R')\nif get() == b'C':\n    put(b'U')\ndrain()\n",
    'lowercase': "ready()\nput(b'R')\nif get() == b'C':\n    put(b'y')\ndrain()\n",
    'joined': "ready()\nput(b'RY')\ndrain()\n",
    'extra': "ready()\nput(b'R')\nif get() == b'C':\n    put(b'YY')\ndrain()\n",
    'die': "pass\n",
    'wrong_ready': "ready()\nput(b'Y')\ndrain()\n",
    'double_ready': "ready()\nput(b'R')\ntime.sleep(0.1)\nput(b'R')\ndrain()\n",
    'early_y': "ready()\nput(b'R')\ntime.sleep(0.1)\nput(b'Y')\ndrain()\n",
    'silent': "drain()\n",
    'late_answer': "ready()\nput(b'R')\nif get() == b'C':\n    time.sleep(1.0)\n    put(b'Y')\ndrain()\n",
    'hung': "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nready()\nput(b'R')\ntime.sleep(60)\n",
    'marker_start': "mark('marker_start')\ndrain()\n",
    'verify_target': "if os.read(0, 1):\n    mark('verify_got_byte')\n",
}


def write_scripts(folder):
    markers = folder / 'markers'
    markers.mkdir()
    header = f'#!{sys.executable} -I\n' + COMMON.replace('__MARKERS__', repr(str(markers)))
    for name, body in SCRIPTS.items():
        path = folder / name
        path.write_text(header + body)
        path.chmod(stat.S_IRWXU)


class LiveSafariMonitorSourceTests(unittest.TestCase):
    def setUp(self):
        self.section = monitor_section()

    def test_public_api(self):
        for required in ('@MainActor\nfinal class LiveSafariMonitor {', '    init(root: URL) {',
                         'func begin(bundle: String, pid: pid_t, windowID: CGWindowID) {',
                         'func check(_ completion: @escaping @MainActor (Bool) -> Void) {',
                         'func stop() {'):
            self.assertIn(required, code(SOURCE.read_text()) if required.startswith('@') else self.section)

    def test_only_safari_bundles_and_exact_argv(self):
        self.assertIn('static let bundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]',
                      self.section)
        self.assertIn('static let command = "live-tab-watch"', self.section)
        self.assertIn('return [command, bundle, String(pid), String(windowID)]', self.section)
        self.assertIn('pid != getpid()', self.section)

    def test_single_byte_protocol_and_bounds(self):
        for required in ('static let begin: UInt8 = 0x42', 'static let ready: UInt8 = 0x52',
                         'static let check: UInt8 = 0x43', 'static let same: UInt8 = 0x59',
                         'chunk.count == 1', 'case (.answering, Byte.same):\n            finish(true)',
                         'var launch: TimeInterval = 2.5 ', 'var check: TimeInterval = 1.5 ',
                         'var lifetime: TimeInterval = 90 '):
            self.assertIn(required, self.section)
        self.assertEqual(1, self.section.count('finish(true)'))

    def test_reuses_strict_signed_launch_and_child(self):
        for required in ('trust = .production(root: root)', 'LiveChannelLaunch.spawn(path: path, arguments: arguments',
                         'trust.verify(started.pid, path) && !ticket.cancelled', 'LiveChannelLaunch.discard(',
                         'LiveChannelWire.environment(from: ProcessInfo.processInfo.environment)',
                         'trust.verify(pid, path)', '!child.reaped', 'LiveChannelChild(spawned, timing: childTiming)'):
            self.assertIn(required, self.section)

    def test_no_logging_persistence_or_controller_dependency(self):
        for forbidden in ('print(', 'NSLog', 'os_log', 'Logger(', 'UserDefaults', 'write(to', 'FileManager',
                          'LiveController', 'URLSession', 'kill(', 'Process(', 'exit(', 'fatalError',
                          'environment[', 'LiveChannelWire.textFrame', 'confirmFrame'):
            self.assertNotIn(forbidden, self.section)

    def test_testing_seam_only_under_its_own_flag(self):
        raw = SOURCE.read_text()
        start = raw.index('#if HAEJO_LIVE_SAFARI_MONITOR_TESTING')
        end = raw.index('#endif', start)
        self.assertIn('init(testingMonitorTrust:', raw[start:end])
        self.assertEqual(1, raw.count('init(testingMonitorTrust:'))
        self.assertEqual(1, raw.count('#if HAEJO_LIVE_SAFARI_MONITOR_TESTING'))


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveSafariMonitorLifecycleTests(unittest.TestCase):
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

    def test_behaviour_swift6_strict_concurrency(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder).resolve()
            build = folder / 'build'
            build.mkdir()
            write_scripts(folder)
            binary = self.compile(build, ['-D', 'HAEJO_LIVE', '-D', 'HAEJO_LIVE_SAFARI_MONITOR_TESTING',
                                          '-swift-version', '6'], FIXTURE.read_text())
            env = {key: value for key, value in os.environ.items() if key in ('HOME', 'PATH', 'LANG', 'TMPDIR')}
            # subprocess.run kills the fixture on timeout; its fake children end on stdin EOF.
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=180, env=env)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-safari-monitor-pass', result.stdout, result.stdout)

    def test_production_build_refuses_unsigned_launcher_before_running_it(self):
        main = '''
import CoreGraphics
import Foundation
let root = URL(fileURLWithPath: CommandLine.arguments[1])
var answers: [Bool] = []
MainActor.assumeIsolated {
    let monitor = LiveSafariMonitor(root: root)
    monitor.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    monitor.check { answers.append($0) }
    let end = Date().addingTimeInterval(10)
    while answers.isEmpty && Date() < end { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.01)) }
    monitor.stop()
}
print(answers.map { $0 ? "true" : "false" }.joined(separator: ","))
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
            binary = self.compile(build, ['-D', 'HAEJO_LIVE', '-swift-version', '6'], main)
            result = subprocess.run([str(binary), str(runtime)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual('false', result.stdout.strip())
            self.assertFalse(sentinel.exists())


if __name__ == '__main__':
    unittest.main()
