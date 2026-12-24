"""Haejo Live launcher boundary, executed headless.

The harness compiles the launcher's OWN source — the unchanged vetted()
schema, its frame I/O and the whole live section — into a temporary binary
and drives HaejoLive.run against a fake in-process helper and a fake Python
child. No signed app, helper, screen, input, model or network is involved;
nothing is built with build.sh and nothing is signed. A second build compiles
the complete launcher unsigned (temporary staging only) to prove that every
live path fails closed before Python could start.
"""
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'launcher/haejo.swift').read_text()
EPOCH = 'a' * 32
BUNDLE = 'com.example.live'
PID, WINDOW = 4242, 77
SWIFTC = ('/Library/Developer/CommandLineTools/usr/bin/swiftc'
          if os.path.exists('/Library/Developer/CommandLineTools/usr/bin/swiftc') else shutil.which('swiftc'))
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'


def swift_target():
    target = re.search(r'^HAEJO_MACOS_TARGET=([0-9.]+)$', (ROOT / 'signing.sh').read_text(), re.M).group(1)
    return f'{platform.machine()}-apple-macos{target}'


def compile_swift(sources, output, optimize=False):
    command = [SWIFTC, *(['-O'] if optimize else []), '-target', swift_target()]
    if os.path.isdir(SDK):
        command += ['-sdk', SDK]
    subprocess.run(command + [str(s) for s in sources] + ['-o', str(output)],
                   check=True, capture_output=True, timeout=600)


def section(start, end):
    return SOURCE[SOURCE.index(start):SOURCE.index(end)]


HARNESS = r'''
// The real call; for the process-version read the kernel can be made to
// report another size (0: unreadable).
func proc_pidinfo(_ pid: Int32, _ flavor: Int32, _ arg: UInt64, _ buffer: UnsafeMutableRawPointer?, _ size: Int32) -> Int32 {
    let wrote = Darwin.proc_pidinfo(pid, flavor, arg, buffer, size)
    if flavor == 17, let forced = ProcessInfo.processInfo.environment["HARNESS_VERSION_SIZE"] { return Int32(forced)! }
    return wrote
}
let args = CommandLine.arguments
let mode = args[1]
func input() -> Any { try! JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) }
func emit(_ value: Any) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .fragmentsAllowed])
    FileHandle.standardOutput.write(data + Data([0x0A]))
}
let fixed = HaejoLive.Directive(bundle: "com.example.live", pid: 4242, windowID: 77, epoch: String(repeating: "a", count: 32))
switch mode {
case "classify":
    emit((input() as! [[String]]).map { argv -> Any in
        switch HaejoLive.classify(argv) {
        case .ordinary: return "ordinary"
        case .refused: return "refused"
        case .live(let d): return [d.bundle, Int(d.pid), Int(d.windowID), d.epoch] as [Any]
        }
    })
case "gate":
    // Steps: {"request": {...}} through admit, {"reply": [type, {...}]} through
    // accept; the menu/Python relays' consent calls: {"final"}, {"card": frame},
    // {"confirm": token} (check, then approve once "forwarded"), {"advance": s}.
    final class Clock: @unchecked Sendable {
        let lock = NSLock(); var now = 1000.0
        func read() -> Double { lock.lock(); defer { lock.unlock() }; return now }
    }
    let clock = Clock()
    let consent = HaejoLive.Consent(clock: { clock.read() })
    let gate = HaejoLive.Gate(fixed, consent: consent)
    emit((input() as! [[String: Any]]).map { step -> Any in
        if step["final"] != nil { consent.noteFinal(); return ["withheld": consent.isWithheld] }
        if step["partial"] != nil { consent.noteSpeech("partial"); return ["withheld": consent.isWithheld] }
        if let card = step["card"] as? [String: Any] { consent.noteCard(card); return ["withheld": consent.isWithheld] }
        if let token = step["confirm"] as? String {
            let valid = consent.checkConfirm(token)
            if valid { consent.approve(token) }
            return ["confirm": valid]
        }
        if let seconds = step["advance"] as? Double {
            clock.lock.lock(); clock.now += seconds; clock.lock.unlock(); return ["advanced": seconds]
        }
        if let reply = step["reply"] as? [Any] {
            return ["accepted": gate.accept(to: reply[0] as! String, reply[1] as! [String: Any])]
        }
        switch gate.admit(step["request"] as! [String: Any]) {
        case .forward(let message): return ["forward": message]
        case .refuse(let code): return ["refuse": code]
        }
    })
case "prestop":
    // A stop that arrives after admission but before the run starts.
    precondition(HaejoLive.StopLatch.shared.arm())
    raise(SIGTERM)
    while !HaejoLive.StopLatch.shared.hasFired { usleep(1_000) }
    exit(HaejoLive.run(fixed, python: args[2], environment: [:], connect: { nil }, helperPeer: { _ in nil }))
case "vetted":
    emit((input() as! [[String: Any]]).map { vetted($0) == nil })
case "reply":
    emit((input() as! [[Any]]).map { HaejoLive.Gate(fixed).accept(to: $0[0] as! String, $0[1] as! [String: Any]) })
case "menu":
    emit((input() as! [String]).map { HaejoLive.menuRequest(Data($0.utf8), epoch: fixed.epoch) != nil })
case "python":
    emit((input() as! [String]).map { HaejoLive.pythonReply(Data($0.utf8), epoch: fixed.epoch) != nil })
case "env":
    emit(HaejoLive.environment(ProcessInfo.processInfo.environment))
case "pipes":
    let problem = HaejoLive.pipesProblem() ?? "ok"
    FileHandle.standardError.write(Data((problem + "\n").utf8))
case "parent":
    emit(HaejoLive.parentProblem(requirement: args.count > 2 ? args[2] : nil) ?? "ok")
case "parent_held":
    // The parent check, once the test says the parent is what it should be.
    print(getppid()); fflush(stdout)
    _ = readLine()
    emit(HaejoLive.parentProblem(requirement: args[2]) ?? "ok")
case "run":
    let env = ProcessInfo.processInfo.environment
    let directive = HaejoLive.Directive(bundle: args[3], pid: Int32(args[4])!, windowID: UInt32(args[5])!, epoch: args[6])
    let behaviour = env["HARNESS_HELPER"] ?? "ok"
    let recordLock = NSLock()
    let logPath = env["HARNESS_HELPER_LOG"]!
    // The fake helper threads live in this process: exit() would end them
    // before they log the launcher's shutdown, so exit waits for them.
    let helpers = DispatchGroup()
    @Sendable func record(_ object: [String: Any]) {
        recordLock.lock(); defer { recordLock.unlock() }
        let fd = open(logPath, O_WRONLY | O_APPEND | O_CREAT, 0o600)
        let data = try! JSONSerialization.data(withJSONObject: object) + Data([0x0A])
        data.withUnsafeBytes { _ = write(fd, $0.baseAddress!, data.count) }
        close(fd)
    }
    let connect: @Sendable () -> Int32? = {
        record(["connect": true])
        if behaviour == "unavailable" { return nil }
        var pair: [Int32] = [0, 0]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0 else { return nil }
        let mine = pair[1]
        helpers.enter()
        Thread {
            // Left only after the eof record and close below (both exits).
            defer { helpers.leave() }
            var buffer = Data()
            var observations = 0
            while let message = readJSONLine(mine, &buffer) {
                record(["request": message])
                var reply: [String: Any] = ["type": "error", "error": "unexpected", "effect": "not_started"]
                switch message["type"] as? String ?? "" {
                case "ping":
                    var caps = ["observe", "act", "session.window_scope"]
                    if behaviour != "old" { caps.append("live.v1") }
                    if behaviour != "no_release" { caps.append("session.release_targets") }
                    reply = ["type": "pong", "trusted": true, "capabilities": caps]
                case "observe":
                    observations += 1
                    reply = ["type": "observation", "obs_id": "o\(observations)", "tree": ""]
                    let later = Int(env["HARNESS_SWITCH_AFTER"] ?? "") ?? Int.max
                    let itemsJSON = observations > later ? env["HARNESS_ITEMS_LATER"] : env["HARNESS_ITEMS"]
                    let items = (try? JSONSerialization.jsonObject(with: Data((itemsJSON ?? "[]").utf8))) ?? [Any]()
                    var live: [String: Any] = ["epoch": message["live_epoch"] ?? "", "pid": message["live_pid"] ?? 0,
                                               "window_id": message["window_scope_id"] ?? 0,
                                               "window_frame": [0, 0, 100, 100], "complete": behaviour != "incomplete",
                                               "items": items]
                    if behaviour == "wrong_epoch" { live["epoch"] = String(repeating: "b", count: 32) }
                    if behaviour != "no_live" { reply["live"] = live }
                case "act":
                    if behaviour == "silent_act" {
                        while readJSONLine(mine, &buffer) != nil {}
                        record(["eof": true]); close(mine); return
                    }
                    reply = ["type": "acted"]
                case "release_targets":
                    reply = ["type": "targets_released", "observation_invalidated": true]
                default: break
                }
                writeJSONLine(mine, reply)
            }
            record(["eof": true]); close(mine)
        }.start()
        return pair[0]
    }
    var environment = HaejoLive.environment(env)
    environment["HARNESS_SCENARIO"] = env["HARNESS_SCENARIO"]!
    let result = HaejoLive.run(directive, python: args[2], environment: environment, connect: connect,
                               helperPeer: { _ in ["pid": 1, "pid_version": 1] })
    // No helper started: the group is empty and this returns at once. A
    // helper still connected here means the launcher never ended it.
    if helpers.wait(timeout: .now() + 2) == .timedOut {
        FileHandle.standardError.write(Data("harness: fake helper never heard the end\n".utf8))
        exit(97)
    }
    exit(result)
default:
    exit(2)
}
'''

FAKE_CHILD = r'''
import json, os, socket, sys, time
scenario = json.load(open(os.environ['HARNESS_SCENARIO']))
path = scenario['report']
fds = []
for fd in range(256):
    try:
        os.fstat(fd); fds.append(fd)
    except OSError:
        pass
report = {'argv': sys.argv[1:], 'env': sorted(os.environ), 'epoch': os.environ.get('HAEJO_LIVE_EPOCH'),
          'pid': os.getpid(), 'fds': fds, 'menu': [], 'replies': [], 'eof': False}
def save():
    with open(path + '.tmp', 'w') as stream:
        json.dump(report, stream)
    os.replace(path + '.tmp', path)
save()
helper = socket.socket(fileno=3)
channel = helper.makefile('rw', encoding='utf-8', newline='\n')
for step in scenario['steps']:
    if 'read_menu' in step:
        line = sys.stdin.readline()
        if not line:
            report['eof'] = True; save(); break
        report['menu'].append(json.loads(line))
    elif 'helper' in step:
        channel.write(json.dumps(step['helper']) + '\n'); channel.flush()
        line = channel.readline()
        report['replies'].append(json.loads(line) if line else None)
    elif 'say' in step:
        sys.stdout.write(step['say'] + '\n'); sys.stdout.flush()
    elif 'wait_eof' in step:
        report['waiting'] = True; save()
        sys.stdin.read()
        report['eof'] = True
    save()
save()
'''


def frame(**fields):
    return json.dumps({'epoch': EPOCH, **fields}, ensure_ascii=False)


PING = {'type': 'ping'}
OBSERVE = {'type': 'observe', 'target': BUNDLE, 'window_scope_id': WINDOW, 'require_window': True}
SET_VALUE = {'type': 'act', 'obs_id': 'o1', 'target': BUNDLE, 'window_scope_id': WINDOW,
             'action': {'name': 'set_value', 'element_index': 3, 'value': '12000'}, 'live_binding': 'c' * 64}
CLICK = {'type': 'act', 'obs_id': 'o1', 'target': BUNDLE, 'window_scope_id': WINDOW,
         'action': {'name': 'click', 'element_index': 4}, 'live_binding': 'd' * 64}
TOKEN = '7' * 32
AMOUNT_FRAME, SUBMIT_FRAME = [10, 20, 100, 24], [120, 20, 50, 24]
ITEMS = [{'index': 3, 'role': 'AXTextField', 'identifier': 'haejo-live-food-amount', 'label': '식비 금액',
          'frame': AMOUNT_FRAME, 'focused': False, 'enabled': True, 'binding': 'c' * 64, 'value': '8000'},
         {'index': 4, 'role': 'AXButton', 'identifier': 'haejo-live-food-submit', 'label': '제출',
          'frame': SUBMIT_FRAME, 'focused': False, 'enabled': True, 'binding': 'd' * 64, 'value': ''}]
# Python's confirm cards for a set_amount and for the fixture's submit.
SET_CARD = {'epoch': EPOCH, 'state': 'confirm', 'reason': 'awaiting_confirmation', 'kind': 'set_amount',
            'token': TOKEN, 'label': '식비 금액', 'amount': 12000, 'previous': 8000, 'row': 1,
            'target_frame': AMOUNT_FRAME, 'window_frame': [0, 0, 100, 100]}
SUBMIT_CARD = {**SET_CARD, 'kind': 'submit', 'reason': 'awaiting_demo_submit', 'amount': 8000,
               'target_frame': SUBMIT_FRAME}
del SUBMIT_CARD['previous']


def items_with(index, **changes):
    return [{**item, **changes} if item['index'] == index else dict(item) for item in ITEMS]


REF = '0123456789abcdef' * 4
BAD_REFERENCES = ['', 'A' * 64, 'a' * 63, 'a' * 65, 'g' * 64, 'a' * 63 + '\n', 'a' * 63 + '\x00',
                  'a' * 62 + 'é', 'a' * 63 + 'ａ', ' ' + 'a' * 63, 1, True, None, ['a' * 64], {'v': 'a' * 64}]


def req(request):
    return {'request': request}


def reply(type_, body):
    return {'reply': [type_, body]}


def observed(obs, complete=True, items=ITEMS):
    """An observe request and the helper's matching live observation."""
    return [req(OBSERVE), observation(obs, complete, items)]


def observation(obs, complete=True, items=ITEMS):
    live = {'epoch': EPOCH, 'pid': PID, 'window_id': WINDOW, 'window_frame': [0, 0, 1, 1],
            'complete': complete, 'items': items}
    return reply('observe', {'type': 'observation', 'obs_id': obs, 'live': live})


RELEASED = reply('release_targets', {'type': 'targets_released', 'observation_invalidated': True})


def approved(card=SET_CARD, fresh=ITEMS, token=TOKEN):
    """The witnessed sequence: final, complete observe, release, one card,
    the menu's confirm forwarded, then a fresh complete observation o2."""
    return [{'final': True}, *observed('o1'), req({'type': 'release_targets'}), RELEASED,
            {'card': card}, {'confirm': token}, *observed('o2', items=fresh)]


def with_(base, **changes):
    out = dict(base)
    for key, value in changes.items():
        if value is KeyError:
            out.pop(key, None)
        else:
            out[key] = value
    return out


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class LiveLauncherHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-launcher-')
        base = Path(cls.folder.name)
        main = base / 'main.swift'
        main.write_text('import Foundation\nimport Darwin\nimport Security\n'
                        'func modelTimeout(_ raw: Any?) -> Double? { 1 }\n'
                        + section('let allowedTypes:', '// MARK: - Socket plumbing')
                        + section('func readJSONLine(', '// MARK: - Environment')
                        + section('// MARK: - Live directive', '// MARK: - End of live directive')
                        + HARNESS)
        cls.binary = base / 'harness'
        compile_swift([main, ROOT / 'SigningPolicy.swift'], cls.binary)
        cls.child = base / 'fake-python'
        cls.child.write_text('#!' + sys.executable + ' -I\n' + FAKE_CHILD)
        cls.child.chmod(0o700)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def call(self, mode, payload=None, *extra):
        result = subprocess.run([str(self.binary), mode, *extra], input=json.dumps(payload).encode(),
                                capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        return json.loads(result.stdout)

    # -- admission ---------------------------------------------------------

    def test_argv_is_exact_and_ordinary_cannot_spell_live(self):
        good = ['haejo', 'live', 'com.example.App-2', '4242', '77', EPOCH]
        cases = [good,
                 ['haejo', 'live', 'a', '1', '1', 'f' * 32],
                 ['haejo', 'live', 'x' * 255, str(2**31 - 1), str(2**32 - 1), EPOCH]]
        refused = [
            good[:-1], good + ['--helper'], ['haejo', 'live', '--helper', *good[2:]],
            with_list(good, 2, '-com.example'), with_list(good, 2, 'com..example'), with_list(good, 2, 'com.example.'),
            with_list(good, 2, '.com'), with_list(good, 2, 'com/example'), with_list(good, 2, 'com example'),
            with_list(good, 2, '한국.app'), with_list(good, 2, 'x' * 256), with_list(good, 2, ''),
            with_list(good, 3, '0'), with_list(good, 3, '042'), with_list(good, 3, '-1'), with_list(good, 3, '+1'),
            with_list(good, 3, str(2**31)), with_list(good, 3, '1.0'), with_list(good, 3, ' 1'),
            with_list(good, 4, '0'), with_list(good, 4, str(2**32)), with_list(good, 4, '0x10'),
            with_list(good, 5, 'A' * 32), with_list(good, 5, 'a' * 31), with_list(good, 5, 'a' * 33),
            with_list(good, 5, 'g' * 32), ['haejo', 'live'],
            with_list(good, 2, 'com.example\n'), with_list(good, 2, 'com.example\r'),
            with_list(good, 3, '1\n'), with_list(good, 4, '1\n'), with_list(good, 5, EPOCH + '\n'),
        ]
        # Only the exact first word is live, exactly as in haejo/cli.py; every
        # other spelling, flag or position is the ordinary CLI, unchanged (and
        # never reaches the live runtime there either).
        ordinary = [['haejo'], ['haejo', 'version'], ['haejo', 'run', 'go live now'],
                    ['haejo', 'observe', 'live', '--helper'], ['haejo', 'help', 'live'],
                    ['haejo', '--task', 't-0123456789abcdef01234567', 'live', *good[2:]],
                    ['haejo', '--task=new', 'live', *good[2:]], ['haejo', '--helper', 'live', *good[2:]],
                    ['haejo', 'LIVE', *good[2:]], ['haejo', ' live', *good[2:]], ['haejo', 'live\t', *good[2:]],
                    ['haejo', 'run', '--live-epoch', EPOCH], ['haejo', 'eval', '--live-fixture']]
        out = self.call('classify', cases + refused + ordinary)
        self.assertEqual(['com.example.App-2', 4242, 77, EPOCH], out[0])
        self.assertEqual(['a', 1, 1, 'f' * 32], out[1])
        self.assertEqual(['x' * 255, 2**31 - 1, 2**32 - 1, EPOCH], out[2])
        self.assertEqual(['refused'] * len(refused), out[3:3 + len(refused)])
        self.assertEqual(['ordinary'] * len(ordinary), out[3 + len(refused):])

    def test_stdio_must_be_anonymous_pipes(self):
        def problem(stdin, stdout=subprocess.PIPE):
            run = subprocess.run([str(self.binary), 'pipes'], stdin=stdin, stdout=stdout,
                                 stderr=subprocess.PIPE, timeout=10)
            return run.stderr.decode().strip()
        self.assertEqual('ok', problem(subprocess.PIPE))
        self.assertEqual('live_stdio_not_pipe', problem(subprocess.DEVNULL))
        with tempfile.TemporaryDirectory() as directory:
            regular = Path(directory) / 'file'
            regular.write_text('{}\n')
            with open(regular) as stream:
                self.assertEqual('live_stdio_not_pipe', problem(stream))
            with open(regular, 'w') as stream:
                self.assertEqual('live_stdio_not_pipe', problem(subprocess.PIPE, stream))
            fifo = Path(directory) / 'fifo'
            os.mkfifo(fifo)
            fd = os.open(fifo, os.O_RDWR)           # never blocks on open
            reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
            try:
                self.assertEqual('live_stdio_named', problem(reader))
            finally:
                os.close(reader); os.close(fd)
        mine, theirs = socket.socketpair()
        with mine, theirs:
            self.assertEqual('live_stdio_not_pipe', problem(theirs.fileno()))
        # The write end given as input is the wrong direction.
        read_end, write_end = os.pipe()
        try:
            self.assertEqual('live_stdio_direction', problem(write_end))
        finally:
            os.close(read_end); os.close(write_end)

    def test_parent_must_satisfy_the_menu_requirement(self):
        foreign = ('identifier "open330.haejo.app" and anchor apple generic and '
                   'certificate leaf[subject.OU] = "ABCDE12345"')
        # The test interpreter is the parent here: never the menu app.
        self.assertEqual('live_launcher_unsigned', self.call('parent'))
        self.assertEqual('live_parent_not_menu', self.call('parent', None, foreign))
        # A shell that does not exec its last command stays the direct parent;
        # it is platform code, so a requirement it satisfies is accepted —
        # proving the check reads the actual direct parent.
        script = '"$0" parent "$1"; exit $?'
        for requirement, expected in (('anchor apple', 'ok'), (foreign, 'live_parent_not_menu')):
            run = subprocess.run(['/bin/sh', '-c', script, str(self.binary), requirement],
                                 capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
            self.assertEqual(expected, json.loads(run.stdout), run.stderr.decode())

    def test_a_parent_that_became_another_program_is_refused(self):
        # Same pid and start time after exec: only the process version tells
        # that the program checked is not the one that started the launcher.
        # The parent is /bin/sh, which stays itself or becomes /bin/sleep.
        for after, requirement, expected in (
                ('exec /bin/sleep 20', 'identifier "com.apple.sleep" and anchor apple', 'live_parent_changed'),
                ('wait', 'anchor apple', 'ok')):
            with self.subTest(after=after):
                run = subprocess.Popen(['/bin/sh', '-c', f'exec 3<&0; "$0" parent_held "$1" <&3 & {after}',
                                        str(self.binary), requirement],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                try:
                    self.assertEqual(run.pid, int(run.stdout.readline()))
                    deadline = time.monotonic() + 10
                    while after != 'wait' and time.monotonic() < deadline:
                        name = subprocess.run(['/bin/ps', '-o', 'comm=', '-p', str(run.pid)], capture_output=True, text=True)
                        if name.stdout.strip().endswith('sleep'):
                            break
                        time.sleep(0.05)
                    run.stdin.write('\n'); run.stdin.flush()
                    self.assertEqual(expected, json.loads(run.stdout.readline()))
                finally:
                    run.kill(); run.wait()
                    run.stdin.close(); run.stdout.close()

    def test_an_unreadable_process_version_is_refused(self):
        script = '"$0" parent "$1"; exit $?'
        for size, expected in (('56', 'ok'), ('0', 'live_parent_unreadable'), ('-1', 'live_parent_unreadable'),
                               ('48', 'live_parent_unreadable'), ('64', 'live_parent_unreadable')):
            run = subprocess.run(['/bin/sh', '-c', script, str(self.binary), 'anchor apple'], capture_output=True,
                                 timeout=10, stdin=subprocess.DEVNULL, env=dict(os.environ, HARNESS_VERSION_SIZE=size))
            self.assertEqual(expected, json.loads(run.stdout), size)

    def test_live_environment_carries_no_task_vault_or_terminal(self):
        env = dict(os.environ, BW_SESSION='fixture-not-a-secret', HAEJO_TASK='t-0123456789abcdef01234567',
                   HAEJO_LEASE_WAIT_SECONDS='5', TERM='xterm', HAEJO_LIVE_EPOCH='f' * 32, SSL_CERT_FILE='/x',
                   HAEJO_HELPER_MODE='warm', LANG='ko_KR.UTF-8')
        run = subprocess.run([str(self.binary), 'env'], capture_output=True, env=env, timeout=10,
                             stdin=subprocess.DEVNULL)
        out = json.loads(run.stdout)
        self.assertTrue(set(out) <= {'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ',
                                     'PATH', 'HAEJO_LAUNCHER'}, out)
        self.assertEqual('/usr/bin:/bin:/usr/sbin:/sbin', out['PATH'])
        self.assertEqual('ko_KR.UTF-8', out['LANG'])

    # -- helper request gate ----------------------------------------------

    def test_gate_forwards_exact_requests_and_injects_live_fields(self):
        out = self.call('gate', [req(PING), *approved(), req(with_(SET_VALUE, obs_id='o2'))])
        self.assertEqual({'forward': PING}, out[0])
        self.assertEqual({'forward': {**OBSERVE, 'live_epoch': EPOCH, 'live_pid': PID}}, out[2])
        self.assertEqual({'forward': {'type': 'release_targets'}}, out[4])
        self.assertEqual([{'accepted': True}] * 2, [out[3], out[5]])
        self.assertEqual([{'withheld': False}, {'confirm': True}], out[6:8])
        self.assertEqual({'forward': {**SET_VALUE, 'obs_id': 'o2', 'live_epoch': EPOCH, 'live_pid': PID}}, out[-1])
        click = self.call('gate', [*approved(SUBMIT_CARD), req(with_(CLICK, obs_id='o2', click_deadline_uptime=12.5))])
        self.assertEqual({'forward': {**CLICK, 'obs_id': 'o2', 'click_deadline_uptime': 12.5, 'live_epoch': EPOCH,
                                      'live_pid': PID}}, click[-1])

    def test_gate_allows_one_act_then_closes(self):
        out = self.call('gate', [*approved(), req(with_(SET_VALUE, obs_id='o2')), *observed('o3'),
                                 req(with_(CLICK, obs_id='o3')), req(PING)])
        self.assertIn('forward', out[-5])
        self.assertEqual([{'refuse': 'live_act_limit'}, {'refuse': 'live_invalidated'}], out[-2:])
        # The count survives a release and a fresh observation.
        out = self.call('gate', [*approved(), req(with_(SET_VALUE, obs_id='o2')), req({'type': 'release_targets'}),
                                 RELEASED, *observed('o3'), req(with_(SET_VALUE, obs_id='o3'))])
        self.assertEqual({'refuse': 'live_act_limit'}, out[-1])

    def test_no_act_without_the_witnessed_confirmation(self):
        act = req(with_(SET_VALUE, obs_id='o2'))
        before = [{'final': True}, *observed('o1'), req({'type': 'release_targets'}), RELEASED]
        moved = items_with(3, frame=[11, 20, 100, 24])
        cases = {
            # Python alone: a complete observation and nothing else.
            'no consent at all': [*observed('o2'), act],
            'card but no confirm': [*before, {'card': SET_CARD}, *observed('o2'), act],
            'card without a menu final': [*observed('o1'), {'card': SET_CARD}, {'confirm': TOKEN},
                                          *observed('o2'), act],
            'confirm with another token': [*before, {'card': SET_CARD}, {'confirm': '8' * 32}, *observed('o2'), act],
            'right token after a wrong one': [*before, {'card': SET_CARD}, {'confirm': '8' * 32},
                                              {'confirm': TOKEN}, *observed('o2'), act],
            'replayed confirm': [*before, {'card': SET_CARD}, {'confirm': TOKEN}, {'confirm': TOKEN},
                                 *observed('o2'), act],
            'confirm after 30 s': [*before, {'card': SET_CARD}, {'advance': 30.5}, {'confirm': TOKEN},
                                   *observed('o2'), act],
            'act 30 s after approval': [*approved(), {'advance': 30.5}, *observed('o3'),
                                        req(with_(SET_VALUE, obs_id='o3'))],
            'observation completed before the confirm': [*before, {'card': SET_CARD}, *observed('o2'),
                                                         {'confirm': TOKEN}, act],
            'observe started before, answered after the confirm': [
                *before, {'card': SET_CARD}, req(OBSERVE), {'confirm': TOKEN}, observation('o2'), act],
            'a second card': [*before, {'card': SET_CARD}, {'card': SET_CARD}, {'confirm': TOKEN},
                              *observed('o2'), act],
            'a new final after the card': [*before, {'card': SET_CARD}, {'final': True}, {'confirm': TOKEN},
                                           *observed('o2'), act],
            'card with no complete observation behind it': [{'final': True}, {'card': SET_CARD},
                                                            {'confirm': TOKEN}, *observed('o2'), act],
            'locate is not a card': [*before, {'card': {**SET_CARD, 'kind': 'locate'}}, {'confirm': TOKEN},
                                     *observed('o2'), act],
            'card without amount': [*before, {'card': with_(SET_CARD, amount=KeyError)}, {'confirm': TOKEN},
                                    *observed('o2'), act],
            'wrong amount': [*approved(), req(with_(SET_VALUE, obs_id='o2', action={
                'name': 'set_value', 'element_index': 3, 'value': '12001'}))],
            'click on a set_amount card': [*approved(), req(with_(CLICK, obs_id='o2'))],
            'set_value on a submit card': [*approved(SUBMIT_CARD), act],
            'another index': [*approved(), req(with_(SET_VALUE, obs_id='o2', action={
                'name': 'set_value', 'element_index': 4, 'value': '12000'}))],
            'switched binding now': [*approved(fresh=items_with(3, binding='e' * 64)), act],
            'new binding asserted by Python': [*approved(fresh=items_with(3, binding='e' * 64)),
                                               req(with_(SET_VALUE, obs_id='o2', live_binding='e' * 64))],
            'moved target': [*approved(fresh=moved), act],
            'disabled target': [*approved(fresh=items_with(3, enabled=False)), act],
            'other role': [*approved(fresh=items_with(3, role='AXButton')), act],
            'submit pair value changed': [*approved(SUBMIT_CARD, fresh=items_with(3, value='9000')),
                                          req(with_(CLICK, obs_id='o2'))],
            'submit pair label changed': [*approved(SUBMIT_CARD, fresh=items_with(3, label='교통비 금액')),
                                          req(with_(CLICK, obs_id='o2'))],
            'submit without its pair': [*approved(SUBMIT_CARD, fresh=[ITEMS[1]]), req(with_(CLICK, obs_id='o2'))],
        }
        for name, steps in cases.items():
            with self.subTest(name):
                out = self.call('gate', steps + [req(PING)])
                self.assertEqual({'refuse': 'live_confirmation_required'}, out[-2])
                self.assertEqual({'refuse': 'live_invalidated'}, out[-1])

    def test_card_must_say_what_the_field_is_and_holds(self):
        act = req(with_(SET_VALUE, obs_id='o2'))
        before = [{'final': True}, *observed('o1'), req({'type': 'release_targets'}), RELEASED]
        flow = {**SET_CARD, 'kind': 'flow', 'reason': 'awaiting_flow_confirmation', 'label': '월말 정산 · 식비 금액'}
        empty = items_with(3, value='')
        # Valid: set_amount, a saved flow, an empty field with no previous, a partial before the final.
        for name, steps in {'set_amount': approved(), 'flow': approved(flow),
                            'empty field': [{'final': True}, *observed('o1', items=empty),
                                            req({'type': 'release_targets'}), RELEASED,
                                            {'card': with_(SET_CARD, previous=KeyError)}, {'confirm': TOKEN},
                                            *observed('o2', items=empty)],
                            'partial first': [{'partial': True}, *approved()]}.items():
            with self.subTest(valid=name):
                self.assertIn('forward', self.call('gate', steps + [act])[-1])
        cases = {
            'substituted label': approved(with_(SET_CARD, label='교통비 금액')),
            'flow label with another field': approved(with_(flow, label='월말 정산 · 교통비 금액')),
            'flow label without a name': approved(with_(flow, label=' · 식비 금액')),
            'flow label that is only the field': approved(with_(flow, label='식비 금액')),
            'wrong old amount': approved(with_(SET_CARD, previous=7000)),
            'old amount withheld from the card': approved(with_(SET_CARD, previous=KeyError)),
            'old amount on an empty field': [{'final': True}, *observed('o1', items=empty),
                                             req({'type': 'release_targets'}), RELEASED, {'card': SET_CARD},
                                             {'confirm': TOKEN}, *observed('o2', items=empty)],
            'field changed after the card': approved(fresh=items_with(3, value='9000')),
            'field renamed after the card': approved(fresh=items_with(3, label='교통비 금액')),
            'no label': approved(with_(SET_CARD, label=KeyError)),
            'empty label': approved(with_(SET_CARD, label='')),
            'label with a bidi override': approved(with_(SET_CARD, label='\uc2dd\ube44\u202e \uae08\uc561')),
            'previous on a submit card': approved(with_(SUBMIT_CARD, previous=8000)),
            'malformed previous': approved(with_(SET_CARD, previous='8000')),
            # Every clock runs from the card: a late confirm buys nothing.
            'act 30 s after issuance, 11 s after a late approval': [
                *before, {'card': SET_CARD}, {'advance': 20.0}, {'confirm': TOKEN}, {'advance': 10.5},
                *observed('o2')],
            # Speech after the final is a new directive.
            'partial after the card': [*before, {'card': SET_CARD}, {'partial': True}, {'confirm': TOKEN},
                                       *observed('o2')],
            'final after the card': [*before, {'card': SET_CARD}, {'final': True}, {'confirm': TOKEN},
                                     *observed('o2')],
            'repeated final before the card': [{'final': True}, {'final': True}, *approved()[1:]],
            'partial after the final': [{'final': True}, {'partial': True}, *approved()[1:]],
        }
        for name, steps in cases.items():
            with self.subTest(name):
                out = self.call('gate', steps + [act])
                self.assertEqual({'refuse': 'live_confirmation_required'}, out[-1])
        submit = {'submit pair renamed': approved(SUBMIT_CARD, fresh=items_with(3, label='교통비 금액')),
                  'submit pair value changed': approved(SUBMIT_CARD, fresh=items_with(3, value='8001')),
                  'submit card with another label': approved(with_(SUBMIT_CARD, label='제출'))}
        for name, steps in submit.items():
            with self.subTest(name):
                out = self.call('gate', steps + [req(with_(CLICK, obs_id='o2'))])
                self.assertEqual({'refuse': 'live_confirmation_required'}, out[-1])

    def test_confirmation_survives_a_second_fresh_observation(self):
        out = self.call('gate', [*approved(), *observed('o3'), req(with_(SET_VALUE, obs_id='o3'))])
        self.assertIn('forward', out[-1])
        out = self.call('gate', [*approved(), req({'type': 'release_targets'}), RELEASED, *observed('o3'),
                                 req(with_(SET_VALUE, obs_id='o3'))])
        self.assertIn('forward', out[-1])
        # The fresh observation must still be newest: o2 is stale once o3 exists.
        out = self.call('gate', [*approved(), *observed('o3'), req(with_(SET_VALUE, obs_id='o2'))])
        self.assertEqual({'refuse': 'live_observation_required'}, out[-1])

    def test_act_needs_the_latest_complete_observation(self):
        cases = {
            'before any observation': [req(SET_VALUE)],
            'observe sent, no reply yet': [req(OBSERVE), req(SET_VALUE)],
            'incomplete observation': [*observed('o1', complete=False), req(SET_VALUE)],
            'observation error': [req(OBSERVE), reply('observe', {'type': 'error', 'error': 'no_window_content'}),
                                  req(SET_VALUE)],
            'after release, before a new observation': [*observed('o1'), req({'type': 'release_targets'}), RELEASED,
                                                        req(SET_VALUE)],
            'release refused by helper': [*observed('o1'), req({'type': 'release_targets'}),
                                          reply('release_targets', {'type': 'error', 'error': 'x'}), req(SET_VALUE)],
            'stale obs id': [*observed('o1'), *observed('o2'), req(SET_VALUE)],
            'unknown obs id': [*observed('o1'), req(with_(SET_VALUE, obs_id='o9'))],
        }
        for name, steps in cases.items():
            with self.subTest(name):
                out = self.call('gate', steps + [req(PING)])
                self.assertEqual({'refuse': 'live_observation_required'}, out[-2])
                self.assertEqual({'refuse': 'live_invalidated'}, out[-1])

    def test_gate_refuses_every_other_shape_and_closes(self):
        bad_actions = [
            {'name': 'set_value', 'element_index': 3, 'value': '0'},
            {'name': 'set_value', 'element_index': 3, 'value': '012'},
            {'name': 'set_value', 'element_index': 3, 'value': '1' * 13},
            {'name': 'set_value', 'element_index': 3, 'value': '1,000'},
            {'name': 'set_value', 'element_index': 3, 'value': '１２'},
            {'name': 'set_value', 'element_index': 3, 'value': '12\n'},
            {'name': 'set_value', 'element_index': 3, 'value': 12},
            {'name': 'set_value', 'element_index': 3, 'value': ''},
            {'name': 'set_value', 'point': {'x': 1, 'y': 1}, 'value': '12'},
            {'name': 'set_value', 'element_index': 3, 'value': '12', 'input_method': 'paste'},
            {'name': 'click', 'element_index': True},
            {'name': 'click', 'element_index': -1},
            {'name': 'click', 'element_index': 1.0},
            {'name': 'click', 'element_index': 100000},
            {'name': 'click', 'point': {'x': 1, 'y': 1}},
            {'name': 'click', 'element_index': 4, 'route': 'pointer'},
            {'name': 'press_key', 'element_index': 4, 'key': 'Return'},
            {'name': 'type_text', 'element_index': 4, 'text': '12'},
            {'name': 'double_click', 'element_index': 4},
            {'name': 'secondary_action', 'element_index': 4, 'action': 'AXPress'},
            {'name': 'menu', 'path': ['File', 'Save']},
            {'name': 'click_point', 'element_index': 0, 'point': {'x': 1, 'y': 1}},
            {'name': 'read', 'element_index': 4},
        ]
        requests = [with_(SET_VALUE, action=a) for a in bad_actions]
        requests += [
            with_(SET_VALUE, live_binding=KeyError), with_(SET_VALUE, live_binding='C' * 64),
            with_(SET_VALUE, live_binding='c' * 63), with_(SET_VALUE, live_binding=1),
            with_(SET_VALUE, target='com.example.other'), with_(SET_VALUE, window_scope_id=78),
            with_(SET_VALUE, window_scope_id=KeyError), with_(SET_VALUE, window_scope_id=77.0),
            with_(SET_VALUE, window_scope_id=True), with_(SET_VALUE, obs_id=''), with_(SET_VALUE, obs_id=KeyError),
            with_(SET_VALUE, submit_authorized=True), with_(SET_VALUE, coordinate_authorized=True),
            with_(SET_VALUE, sensitive_input_authorized=True), with_(SET_VALUE, credential_origin='https://x'),
            with_(SET_VALUE, live_epoch=EPOCH), with_(SET_VALUE, live_pid=PID),
            with_(SET_VALUE, task_id='t-0123456789abcdef01234567'), with_(SET_VALUE, lease_wait_seconds=5),
            with_(CLICK, save_panel_token='p'), with_(SET_VALUE, click_deadline_uptime=12.5),
            with_(OBSERVE, live_binding='c' * 64), with_(OBSERVE, target='com.example.other'),
            with_(OBSERVE, window_scope_id=KeyError), with_(OBSERVE, window_scope_id=1),
            with_(OBSERVE, live_epoch=EPOCH), with_(OBSERVE, reveal=['x']), with_(OBSERVE, continuation='abc'),
            with_(OBSERVE, require_window=1), with_(OBSERVE, window_identity=1), with_(OBSERVE, mode='tree_full'),
            with_(PING, extra=1), with_(PING, live_binding='c' * 64),
            {'type': 'ask', 'prompt': 'x'}, {'type': 'ask_cancel', 'cancel_id': '0123456789abcdef'},
            {'type': 'window_list', 'target': BUNDLE}, {'type': 'list_targets'},
            {'type': 'foreground_begin', 'target': BUNDLE}, {'type': 'capture', 'target': BUNDLE, 'obs_id': 'o1'},
            {'type': 'task_release', 'task_id': 't-0123456789abcdef01234567'},
            {'type': 'probe', 'target': BUNDLE, 'obs_id': 'o1', 'element_index': 1, 'window_scope_id': WINDOW},
            {'type': 'tab_select', 'target': BUNDLE, 'window_scope_id': WINDOW, 'tab': {'index': 0}},
            {}, {'type': 7},
        ]
        for request in requests:
            with self.subTest(request=request):
                # A current observation exists, so only the shape can refuse.
                out = self.call('gate', [*observed('o1'), req(request), req(PING)])
                self.assertIn('refuse', out[2])
                self.assertNotEqual({'refuse': 'live_observation_required'}, out[2])
                self.assertEqual({'refuse': 'live_invalidated'}, out[3], 'a refusal closes the gate')

    def test_ordinary_vetting_still_refuses_live_fields(self):
        self.assertEqual([False, False, False, True], self.call('vetted', [
            with_(OBSERVE, live_epoch=EPOCH), with_(OBSERVE, live_pid=PID),
            {k: v for k, v in SET_VALUE.items()},
            {k: v for k, v in SET_VALUE.items() if k != 'live_binding'}]))

    def test_helper_replies_must_keep_the_live_contract(self):
        live = {'epoch': EPOCH, 'pid': PID, 'window_id': WINDOW, 'window_frame': [0, 0, 1, 1],
                'complete': False, 'items': []}
        good_pong = {'type': 'pong', 'capabilities': ['live.v1', 'session.window_scope', 'session.release_targets',
                                                      'observe']}
        good_obs = {'type': 'observation', 'obs_id': 'o1', 'live': live}
        released = {'type': 'targets_released', 'observation_invalidated': True}
        rows = [['ping', good_pong], ['observe', good_obs], ['ping', {'type': 'error', 'error': 'helper_busy'}],
                ['observe', {'type': 'error', 'error': 'no_window_content'}], ['act', {'type': 'acted'}],
                ['release_targets', released],
                ['release_targets', {'type': 'error', 'error': 'target_release_unavailable'}],
                ['ping', {'type': 'pong', 'capabilities': ['session.window_scope', 'session.release_targets']}],
                ['ping', {'type': 'pong', 'capabilities': ['live.v1', 'session.release_targets']}],
                ['ping', {'type': 'pong', 'capabilities': ['live.v1', 'session.window_scope']}],
                ['ping', {'type': 'pong'}],
                ['release_targets', with_(released, observation_invalidated=False)],
                ['release_targets', with_(released, observation_invalidated=1)],
                ['release_targets', with_(released, observation_invalidated=KeyError)],
                ['observe', {'type': 'observation', 'obs_id': 'o1'}],
                ['observe', with_(good_obs, live=with_(live, epoch='b' * 32))],
                ['observe', with_(good_obs, live=with_(live, pid=PID + 1))],
                ['observe', with_(good_obs, live=with_(live, window_id=WINDOW + 1))],
                ['observe', with_(good_obs, live=with_(live, complete=KeyError))],
                ['observe', with_(good_obs, live=with_(live, complete=1))],
                ['observe', with_(good_obs, live=with_(live, items=KeyError))],
                ['observe', with_(good_obs, live=with_(live, pid=True))]]
        self.assertEqual([True] * 7 + [False] * 15, self.call('reply', rows))

    # -- menu frames -------------------------------------------------------

    def test_menu_requests_are_exact_bounded_and_epoch_bound(self):
        good = [frame(type='partial', text='금액 만이천원'), frame(type='final', text=''),
                frame(type='final', text='가' * 1365), frame(type='confirm', token='0' * 32)]
        bad = [frame(type='final', text='가' * 1366), frame(type='final'), frame(type='confirm', token='0' * 31),
               frame(type='confirm', token='A' * 32), frame(type='confirm', token='0' * 32, text='x'),
               frame(type='final', text='x', token='0' * 32), frame(type='final', text=1),
               frame(type='cancel'), frame(type='final', text='x', extra=1),
               json.dumps({'epoch': 'b' * 32, 'type': 'final', 'text': 'x'}),
               json.dumps({'type': 'final', 'text': 'x'}), json.dumps([EPOCH]), 'not json',
               '{"epoch":"' + EPOCH + '","type":"final","text":"' + 'x' * 16400 + '"}']
        self.assertEqual([True] * len(good) + [False] * len(bad), self.call('menu', good + bad))

    def test_python_replies_are_static_codes_and_bounded_fields(self):
        good = [frame(state='preview', reason='heard_amount', amount=12000, kind='set_amount', label='금액',
                      window_frame=[0, 0, 800, 600], target_frame=[-10.5, 20, 100, 24], row=1),
                frame(state='confirm', reason='awaiting_confirm', token='f' * 32, amount=1, previous=0, kind='submit'),
                frame(state='verified', reason='readback_matched', number=0),
                frame(state='preview', reason='x', number=9999, window_frame=[-1e6, 1e6, 100_000, 0.5]),
                frame(state='preview', reason='a' * 64, label='a' * 512, row=100_000,
                      target_frame=[1e6, -1e6, 0.5, 100_000]),
                frame(state='preview', reason='a_b9', label='월말 정산 · 식비 금액'),
                frame(state='unknown', reason='dispatched_unverified')]
        bad = [frame(state='preview', reason='x', text='echo'), frame(state='bogus', reason='x'),
               frame(state='preview', reason='Has Space'), frame(state='preview', reason='a' * 65),
               frame(state='preview', reason='x', token='f' * 32), frame(state='confirm', reason='x'),
               frame(state='confirm', reason='x', token='F' * 32), frame(state='preview', reason='x', amount=-1),
               frame(state='preview', reason='x', amount=10**12), frame(state='preview', reason='x', amount=1.5),
               frame(state='preview', reason='x', amount=True), frame(state='preview', reason='x', row=0),
               frame(state='preview', reason='x', kind='type'), frame(state='preview', reason='x', label='a\nb'),
               frame(state='preview', reason='x', label='a' * 513),
               frame(state='preview', reason='x', window_frame=[0, 0, -1, 1]),
               frame(state='preview', reason='x', window_frame=[0, 0, 0, 1]),
               frame(state='preview', reason='x', target_frame=[0, 0, 1, 0]),
               frame(state='preview', reason='x', target_frame=[1e6 + 1, 0, 1, 1]),
               frame(state='preview', reason='x', target_frame=[0, 0, 1e6 + 1, 1]),
               frame(state='preview', reason='x', number=-1), frame(state='preview', reason='x', number=10000),
               frame(state='preview', reason='x', number=1.5),
               frame(state='preview', reason='x', window_frame=[0, 0, 100_001, 1]),
               frame(state='preview', reason='x', target_frame=[0, 0, 1, 100_000.5]),
               frame(state='preview', reason='x', target_frame=[0, -1e6 - 1, 1, 1]),
               frame(state='preview', reason='x', row=100_001),
               frame(state='preview', reason='reason\n'), frame(state='preview', reason='_x'),
               frame(state='preview', reason='Ab'), frame(state='preview', reason=''),
               frame(state='preview', reason='a-b'), frame(state='preview', reason='한'),
               frame(state='preview', reason='a' * 65)]
        bad += [frame(state='preview', reason='x', label=text)
                for text in ('', '\u200b', '\uc2dd\u200b\uae08', '\u202e\uc2dd', 'a\u2066b', 'a\u2028b',
                             'a\u2029b', 'a\u0085b', 'a\tb', 'a\x00b', '\ufeffa', 'a\u00adb', 'a\u200eb',
                             'a\x7fb', 'a' * 511 + '\uac00')]
        bad += [json.dumps({'epoch': EPOCH, 'state': 'preview', 'reason': 'x', 'label': text})
                for text in ('\ufeffa', 'a\ufeff', '\u200ba', '\u202ea')]
        bad += [frame(state='preview', reason='x').replace('"reason"', '"label": "\\uFEFFa", "reason"')]
        bad += [
               frame(state='preview', reason='x', window_frame=[0, 0, 1]),
               frame(state='preview', reason='x', target_frame=[0, 0, 1, 'x']),
               json.dumps({'epoch': 'b' * 32, 'state': 'preview', 'reason': 'x'}),
               json.dumps({'state': 'preview', 'reason': 'x'}), frame(state='preview')]
        self.assertEqual([True] * len(good) + [False] * len(bad), self.call('python', good + bad))

    def test_reference_digest_is_optional_exact_and_text_only_on_requests(self):
        good = [frame(type='partial', text='아니, 오른쪽 거', reference=REF),
                frame(type='final', text='그거 말고 옆에 거', reference=REF),
                frame(type='final', text='식비 금액 어디야?')]                  # absent: unchanged
        bad = [frame(type='confirm', token='0' * 32, reference=REF)]
        bad += [frame(type='final', text='x', reference=value) for value in BAD_REFERENCES]
        bad += [frame(type='final', text='x', reference=REF, extra=1),
                frame(type='final', reference=REF)]
        self.assertEqual([True] * len(good) + [False] * len(bad), self.call('menu', good + bad))

    def test_reference_digest_only_on_a_located_locate_reply(self):
        located = dict(state='located', reason='located_amount', kind='locate', label='식비 금액',
                       target_frame=[10, 20, 100, 24])
        good = [frame(**located, reference=REF), frame(**located)]
        bad = [frame(**with_(located, kind='set_amount'), reference=REF),
               frame(**with_(located, kind=KeyError), reference=REF),
               frame(**with_(located, kind='submit'), reference=REF),
               frame(**with_(located, kind='flow'), reference=REF)]
        bad += [frame(state=s, reason='x', kind='locate', reference=REF)
                for s in ('preview', 'held', 'stopped', 'verified', 'dispatched', 'unknown', 'error')]
        bad += [frame(state='confirm', reason='x', kind='locate', token='f' * 32, reference=REF)]
        bad += [frame(**located, reference=value) for value in BAD_REFERENCES]
        self.assertEqual([True] * len(good) + [False] * len(bad), self.call('python', good + bad))

    def test_reference_never_crosses_to_the_helper(self):
        for request in (with_(OBSERVE, reference=REF), with_(SET_VALUE, reference=REF), with_(PING, reference=REF),
                        {'type': 'release_targets', 'reference': REF}):
            with self.subTest(type=request['type']):
                out = self.call('gate', [*observed('o1'), req(request), req(PING)])
                self.assertIn('refuse', out[2])
                self.assertEqual({'refuse': 'live_invalidated'}, out[3])

    # -- the run, end to end ----------------------------------------------

    def test_reference_round_trip_reaches_only_menu_and_python(self):
        located = frame(state='located', reason='located_amount', kind='locate', label='식비 금액', reference=REF)
        proc, report, log = self.start_run([{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE},
                                            {'say': located}])
        spoken = frame(type='final', text='아니, 오른쪽 거', reference=REF)
        proc.stdin.write((spoken + '\n').encode()); proc.stdin.flush()
        self.assertEqual(0, proc.wait(timeout=20))
        self.assertEqual([json.loads(located)], [json.loads(l) for l in proc.stdout.read().decode().splitlines()])
        self.assertEqual([json.loads(spoken)], self.read_json(report)['menu'])
        self.assertNotIn(REF, json.dumps(self.helper_log(log)), 'no digest reaches the helper')
        self.assertNotIn(REF, proc.stderr.read().decode())
        self.assertNotIn(REF, json.dumps(self.read_json(report)['argv']))


    def start_run(self, steps, helper='ok', env_extra=None):
        work = Path(tempfile.mkdtemp(prefix='haejo-live-run-'))
        self.addCleanup(shutil.rmtree, work, True)
        report, log = work / 'report.json', work / 'helper.jsonl'
        (work / 'scenario.json').write_text(json.dumps({'report': str(report), 'steps': steps}))
        env = {'HOME': str(work), 'LANG': 'C', 'HARNESS_SCENARIO': str(work / 'scenario.json'),
               'HARNESS_HELPER_LOG': str(log), 'HARNESS_HELPER': helper, 'HARNESS_ITEMS': json.dumps(ITEMS),
               'BW_SESSION': 'fixture-not-a-secret', 'HAEJO_TASK': 't-0123456789abcdef01234567',
               **(env_extra or {})}
        proc = subprocess.Popen([str(self.binary), 'run', str(self.child), BUNDLE, str(PID), str(WINDOW), EPOCH],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        def stop():
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    stream.close()
                except OSError:
                    pass
        self.addCleanup(stop)
        return proc, report, log

    def wait_for(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.02)
        self.fail('condition not reached')

    @staticmethod
    def read_json(path):
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return None

    @staticmethod
    def helper_log(path):
        try:
            return [json.loads(line) for line in path.read_text().splitlines()]
        except OSError:
            return []

    def child_gone(self, pid, timeout=4):
        def gone():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
            return False
        return self.wait_for(gone, timeout)

    @staticmethod
    def until_card(card):
        """As haejo/live_runtime does: read the final, preview, release before
        the card, show it, read the menu's confirm, then observe afresh."""
        return [{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE}, {'helper': {'type': 'release_targets'}},
                {'say': json.dumps(card, ensure_ascii=False)}, {'read_menu': True}, {'helper': OBSERVE}]

    def speak_and_confirm(self, proc, token=TOKEN, before_confirm=None):
        """The menu: one final, then the person's confirm for the card shown."""
        spoken = frame(type='final', text='금액 만이천원으로 바꿔')
        proc.stdin.write((spoken + '\n').encode()); proc.stdin.flush()
        card = json.loads(proc.stdout.readline())
        if before_confirm:
            self.assertTrue(before_confirm())
        confirm = frame(type='confirm', token=token)
        proc.stdin.write((confirm + '\n').encode()); proc.stdin.flush()
        return spoken, card, confirm

    def test_happy_path_one_act_injected_and_frames_forwarded(self):
        verified = frame(state='verified', reason='readback_matched', amount=12000)
        steps = self.until_card(SET_CARD) + [{'helper': with_(SET_VALUE, obs_id='o2')},
                                             {'helper': with_(CLICK, obs_id='o2')}, {'helper': OBSERVE},
                                             {'say': verified}]
        proc, report, log = self.start_run(steps)
        spoken, card, confirm = self.speak_and_confirm(proc)
        self.assertEqual(SET_CARD, card)
        self.assertEqual(0, proc.wait(timeout=20))
        out = [json.loads(line) for line in proc.stdout.read().decode().splitlines()]
        self.assertEqual([json.loads(verified)], out)
        self.assertNotIn('만이천', proc.stderr.read().decode(), 'no echo of the directive')
        r = self.read_json(report)
        self.assertEqual(['-I', '-B', '-m', 'haejo.cli', 'live', BUNDLE, str(PID), str(WINDOW)], r['argv'])
        self.assertEqual(EPOCH, r['epoch'])
        self.assertEqual([0, 1, 2, 3], r['fds'], 'only stdio and the helper channel reach Python')
        self.assertNotIn('BW_SESSION', r['env'])
        self.assertNotIn('HAEJO_TASK', r['env'])
        self.assertIn('HAEJO_HELPER_FD', r['env'])
        self.assertEqual([json.loads(spoken), json.loads(confirm)], r['menu'])
        pong, first, released, fresh, acted, second, after = r['replies']
        self.assertEqual(['live_launcher_v1'], pong['launcher_capabilities'])
        self.assertEqual({'pid': 1, 'pid_version': 1}, pong['helper_peer'])
        self.assertEqual((EPOCH, 'o1', 'o2'), (first['live']['epoch'], first['obs_id'], fresh['obs_id']))
        self.assertEqual({'type': 'targets_released', 'observation_invalidated': True}, released)
        self.assertEqual('acted', acted['type'])
        self.assertEqual({'type': 'error', 'error': 'live_act_limit', 'effect': 'not_started'}, second)
        self.assertEqual('error', after['type'], 'the gate stays closed after a refusal')
        entries = self.helper_log(log)
        requests = [e['request'] for e in entries if 'request' in e]
        injected = {**OBSERVE, 'live_epoch': EPOCH, 'live_pid': PID}
        self.assertEqual([PING, PING, injected, {'type': 'release_targets'}, injected,
                          {**SET_VALUE, 'obs_id': 'o2', 'live_epoch': EPOCH, 'live_pid': PID}], requests)
        self.assertEqual(1, sum('connect' in e for e in entries))
        self.assertTrue(any('eof' in e for e in entries), 'the helper heard the end')

    def test_old_or_unbound_helper_never_receives_observe_or_act(self):
        for helper in ('old', 'no_release', 'no_live', 'wrong_epoch', 'unavailable', 'incomplete'):
            with self.subTest(helper=helper):
                proc, report, log = self.start_run([{'helper': PING}, {'helper': OBSERVE}, {'helper': SET_VALUE},
                                                    {'helper': PING}], helper=helper)
                self.assertEqual(0, proc.wait(timeout=20))
                replies = self.read_json(report)['replies']
                self.assertTrue(all(reply['type'] == 'error' for reply in replies[-2:]), replies)
                self.assertTrue(all(reply.get('effect') == 'not_started' for reply in replies[-2:]), replies)
                entries = self.helper_log(log)
                types = [e['request']['type'] for e in entries if 'request' in e]
                self.assertNotIn('act', types)
                self.assertEqual(1, sum('connect' in e for e in entries), 'never reconnected')
                if helper in ('old', 'no_release'):
                    self.assertEqual(['ping'], types)
                    self.assertEqual('helper_live_unavailable', replies[0]['error'])
                if helper == 'unavailable':
                    self.assertEqual([], types)
                if helper in ('no_live', 'wrong_epoch'):
                    self.assertEqual('helper_live_unavailable', replies[1]['error'])
                if helper == 'incomplete':
                    self.assertEqual('live_observation_required', replies[2]['error'])

    def test_forged_or_absent_confirmation_never_reaches_the_helper(self):
        cases = {'forged token': ('8' * 32, self.until_card(SET_CARD)),
                 # Python acts before the menu's confirm arrives.
                 'act on an observation taken before the confirm': (TOKEN, self.until_card(SET_CARD)[:5] + [{'helper': OBSERVE},
                                                                               {'read_menu': True}])}
        for name, (token, steps) in cases.items():
            with self.subTest(name):
                proc, report, log = self.start_run(steps + [{'helper': with_(SET_VALUE, obs_id='o2')}])
                # The early observe must reach the helper before the confirm does.
                observes = lambda: sum(e.get('request', {}).get('type') == 'observe' for e in self.helper_log(log))
                self.speak_and_confirm(proc, token, before_confirm=(
                    (lambda: self.wait_for(lambda: observes() >= 2)) if token == TOKEN else None))
                self.assertEqual(0, proc.wait(timeout=20))
                r = self.read_json(report)
                self.assertEqual(token, r['menu'][1]['token'], 'Python still hears the confirm frame')
                self.assertEqual({'type': 'error', 'error': 'live_confirmation_required', 'effect': 'not_started'},
                                 r['replies'][-1])
                types = [e['request']['type'] for e in self.helper_log(log) if 'request' in e]
                self.assertNotIn('act', types)

    def test_sigterm_after_input_reports_unknown_and_stops_everything(self):
        proc, report, log = self.start_run(self.until_card(SUBMIT_CARD) + [{'helper': with_(CLICK, obs_id='o2')}],
                                           helper='silent_act')
        self.speak_and_confirm(proc)
        self.wait_for(lambda: any(e.get('request', {}).get('type') == 'act' for e in self.helper_log(log)))
        pid = self.read_json(report)['pid']
        started = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(75, proc.wait(timeout=10))
        self.assertLess(time.monotonic() - started, 4)
        out = [json.loads(line) for line in proc.stdout.read().decode().splitlines()]
        self.assertEqual([{'epoch': EPOCH, 'state': 'unknown', 'reason': 'terminated'}], out)
        self.assertTrue(any('eof' in e for e in self.helper_log(log)), 'helper disconnected')
        self.assertTrue(self.child_gone(pid))

    def test_stop_during_startup_never_starts_python(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'started'
            script = Path(directory) / 'python'
            script.write_text('#!/bin/sh\n: > "' + str(marker) + '"\n')
            script.chmod(0o700)
            run = subprocess.run([str(self.binary), 'prestop', str(script)], stdin=subprocess.PIPE,
                                 capture_output=True, timeout=10)
            self.assertEqual(75, run.returncode)
            self.assertFalse(marker.exists())

    def test_menu_eof_revokes_an_act_in_flight_and_all_later_traffic(self):
        proc, report, log = self.start_run(self.until_card(SUBMIT_CARD) + [{'helper': with_(CLICK, obs_id='o2')},
                                                                           {'helper': OBSERVE}], helper='silent_act')
        self.speak_and_confirm(proc)
        self.wait_for(lambda: any(e.get('request', {}).get('type') == 'act' for e in self.helper_log(log)))
        started = time.monotonic()
        proc.stdin.close()
        self.wait_for(lambda: any('eof' in e for e in self.helper_log(log)), timeout=2)
        self.assertLess(time.monotonic() - started, 0.9, 'revoked at once, not after a grace period')
        # Python finished on its own within the grace: a graceful exit.
        self.assertEqual(0, proc.wait(timeout=10))
        replies = self.read_json(report)['replies']
        self.assertEqual({'type': 'error', 'error': 'helper_unavailable', 'effect': 'unknown'}, replies[4])
        self.assertEqual(('error', 'not_started'), (replies[5]['type'], replies[5]['effect']))
        types = [e['request']['type'] for e in self.helper_log(log) if 'request' in e]
        self.assertEqual(['ping', 'ping', 'observe', 'release_targets', 'observe', 'act'], types)

    def test_menu_eof_before_input_blocks_every_later_request(self):
        proc, report, log = self.start_run([{'helper': PING}, {'helper': OBSERVE}, {'wait_eof': True},
                                            {'helper': OBSERVE}, {'helper': CLICK}])
        self.wait_for(lambda: (self.read_json(report) or {}).get('waiting'))
        proc.stdin.close()
        self.assertEqual(0, proc.wait(timeout=10))
        replies = self.read_json(report)['replies']
        self.assertEqual(['error', 'error'], [r['type'] for r in replies[2:]])
        types = [e['request']['type'] for e in self.helper_log(log) if 'request' in e]
        self.assertEqual(['ping', 'ping', 'observe'], types)
        self.assertTrue(any('eof' in e for e in self.helper_log(log)))

    def test_python_cannot_claim_a_verified_click(self):
        verified = frame(state='verified', reason='readback_matched')
        proc, report, log = self.start_run(self.until_card(SUBMIT_CARD) + [
            {'helper': with_(CLICK, obs_id='o2')}, {'say': verified}, {'read_menu': True}])
        self.speak_and_confirm(proc)
        self.assertEqual(75, proc.wait(timeout=10))
        self.assertEqual('acted', self.read_json(report)['replies'][-1]['type'])
        out = [json.loads(line) for line in proc.stdout.read().decode().splitlines()]
        self.assertEqual([{'epoch': EPOCH, 'state': 'unknown', 'reason': 'python_frame_refused'}], out)

    def test_launcher_death_is_eof_to_python_even_with_menu_input_open(self):
        proc, report, log = self.start_run([{'wait_eof': True}])
        self.wait_for(lambda: (self.read_json(report) or {}).get('waiting'))
        pid = self.read_json(report)['pid']
        proc.kill()                       # no handler runs: only the kernel closes our ends
        proc.wait(timeout=10)
        # The test still holds the menu's input writer open.
        self.assertFalse(proc.stdin.closed)
        self.wait_for(lambda: (self.read_json(report) or {}).get('eof'), timeout=5)
        self.assertTrue(self.child_gone(pid))

    def test_menu_eof_reaches_python(self):
        proc, report, log = self.start_run([{'wait_eof': True}])
        self.wait_for(lambda: (self.read_json(report) or {}).get('waiting'))
        proc.stdin.close()
        self.assertEqual(0, proc.wait(timeout=10))
        self.assertTrue(self.read_json(report)['eof'])

    def test_refused_menu_frame_invalidates_the_run(self):
        bad = [frame(type='final', text='x', extra=1), json.dumps({'epoch': 'b' * 32, 'type': 'final', 'text': 'x'}),
               frame(type='confirm', token='0' * 31), 'not json', frame(type='final', text='x' * 20000)]
        for line in bad:
            with self.subTest(line=line[:40]):
                proc, report, log = self.start_run([{'helper': PING}, {'read_menu': True}, {'read_menu': True}])
                self.wait_for(lambda: self.read_json(report) and self.read_json(report)['replies'])
                pid = self.read_json(report)['pid']
                proc.stdin.write((line + '\n').encode()); proc.stdin.flush()
                self.assertEqual(75, proc.wait(timeout=10))
                out = [json.loads(l) for l in proc.stdout.read().decode().splitlines()]
                self.assertEqual([{'epoch': EPOCH, 'state': 'error', 'reason': 'menu_frame_refused'}], out)
                self.assertEqual([], self.read_json(report)['menu'], 'nothing reached Python')
                self.assertTrue(any('eof' in e for e in self.helper_log(log)))
                self.assertTrue(self.child_gone(pid))

    def test_refused_python_frame_never_reaches_the_menu(self):
        echo = frame(state='preview', reason='heard', text='금액 만이천원')
        proc, report, log = self.start_run([{'say': echo}, {'read_menu': True}])
        self.assertEqual(75, proc.wait(timeout=10))
        out = proc.stdout.read().decode()
        self.assertNotIn('만이천', out)
        self.assertEqual([{'epoch': EPOCH, 'state': 'error', 'reason': 'python_frame_refused'}],
                         [json.loads(l) for l in out.splitlines()])


def with_list(argv, index, value):
    out = list(argv)
    out[index] = value
    return out


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class UnsignedLauncherFailsClosed(unittest.TestCase):
    """The complete launcher, compiled as build.sh does but never signed."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-full-')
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
                       ROOT / 'RuntimeStatus.swift', ROOT / 'launcher/HelperModeClient.swift'],
                      cls.launcher, optimize=True)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def run_launcher(self, *args, stdin=subprocess.PIPE):
        result = subprocess.run([str(self.launcher), *args], stdin=stdin, capture_output=True, timeout=30)
        self.assertFalse(self.marker.exists(), 'Python must not start')
        return result.returncode, result.stderr.decode()

    def test_well_formed_live_from_an_unsigned_launcher_is_refused(self):
        code, err = self.run_launcher('live', BUNDLE, str(PID), str(WINDOW), EPOCH)
        self.assertEqual((77, 'haejo: live refused (live_launcher_unsigned)\n'), (code, err))

    def test_stdio_is_checked_before_signatures(self):
        code, err = self.run_launcher('live', BUNDLE, str(PID), str(WINDOW), EPOCH, stdin=subprocess.DEVNULL)
        self.assertEqual((77, 'haejo: live refused (live_stdio_not_pipe)\n'), (code, err))

    def test_malformed_or_forged_live_is_refused_without_echo(self):
        for args in (('live', BUNDLE, str(PID), str(WINDOW)), ('live', BUNDLE, str(PID), str(WINDOW), EPOCH, '--helper'),
                     ('live', 'bad bundle', str(PID), str(WINDOW), EPOCH),
                     ('live', BUNDLE, str(os.getpid()), str(WINDOW), EPOCH)):
            with self.subTest(args=args):
                code, err = self.run_launcher(*args)
                self.assertEqual((64, 'haejo: live refused (live_arguments_refused)\n'), (code, err))

    def test_ordinary_commands_take_the_ordinary_path(self):
        for args in (('version',), ('LIVE', BUNDLE), ('run', '--live-epoch', EPOCH),
                     ('--task', 't-0123456789abcdef01234567', 'live', BUNDLE, str(PID), str(WINDOW), EPOCH)):
            with self.subTest(args=args):
                code, err = self.run_launcher(*args)
                self.assertNotIn('live refused', err)
                self.assertEqual(78, code, 'an unsigned launcher stops at its own signature check, as before')


class LiveSourceShape(unittest.TestCase):
    def test_live_run_uses_a_fresh_per_command_helper_before_the_ordinary_child(self):
        dispatch = SOURCE.index('if let liveDirective {')
        self.assertLess(SOURCE.index('@Sendable func startSelectedHelper()'), dispatch)
        self.assertLess(dispatch, SOURCE.index('// MARK: - Child on an inherited socket'))
        block = SOURCE[dispatch:SOURCE.index('// MARK: - Child on an inherited socket')]
        self.assertIn('connect: { startHelper() }', block)
        self.assertNotIn('startSelectedHelper', block)
        self.assertIn('exit(code)', block)
        # Admission happens before anything is created or any signature exits.
        admit = SOURCE.index('let liveDirective = HaejoLive.admitOrExit(CommandLine.arguments)')
        self.assertLess(admit, SOURCE.index('guard FileManager.default.isExecutableFile(atPath: python.path)'))
        self.assertLess(admit, SOURCE.index('let helperRequirement ='))
        # Stops are caught from admission on, before the rendezvous directory
        # exists, so exit() (and its atexit cleanup) is the only way out.
        self.assertLess(admit, SOURCE.index('let runDir = String(cString: dirC)'))
        admission = section('    static func admitOrExit(', '    final class StopLatch')
        self.assertLess(admission.index('parentProblem('), admission.index('StopLatch.shared.arm()'))

    def test_live_section_spawns_with_closed_default_and_restored_signals(self):
        live = section('// MARK: - Live directive', '// MARK: - End of live directive')
        self.assertIn('POSIX_SPAWN_CLOEXEC_DEFAULT', live)
        self.assertIn('POSIX_SPAWN_SETSIGDEF', live)
        self.assertNotIn('NSLog', live)
        self.assertNotIn('print(', live)
        self.assertIn('static let menuIdentifier = "open330.haejo.app"', live)


if __name__ == '__main__':
    unittest.main()
