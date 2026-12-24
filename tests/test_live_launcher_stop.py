"""Haejo Live launcher: a spoken stop that does not queue behind Python.

The harness compiles the launcher's OWN live section into a temporary binary.
Two kinds of check run on it, all on synthetic data (no signed app, real
helper, screen, input, audio or network):

- HaejoLive.Run driven directly over a private pipe and socketpair. The pipe
  is filled and then given a little room, so another thread is stopped in the
  middle of a menu frame while holding the menu lock. That makes "the stop
  revoked the helper without waiting for the menu" an observed order.
- HaejoLive.run against a fake in-process helper and a fake Python child. The
  helper's Nth observation waits on a barrier file, and notices (and records)
  its connection being shut down while it waits. The test creates the barrier
  only after it has read the launcher's answer.

Every read from a child has a deadline: raw fd, select and os.read only.
"""
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata
import unittest
import array

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from haejo.live_intent import _STOP, classify  # noqa: E402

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


def section(start, end, source=None):
    source = SOURCE if source is None else source
    return source[source.index(start):source.index(end)]


HARNESS = r'''
let args = CommandLine.arguments
func input() -> Any { try! JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) }
func emit(_ value: Any) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .fragmentsAllowed])
    FileHandle.standardOutput.write(data + Data([0x0A]))
}
final class Box: @unchecked Sendable {
    let lock = NSLock(); var done = false; var result = false
    func set(_ value: Bool) { lock.lock(); result = value; done = true; lock.unlock() }
    var finished: Bool { lock.lock(); defer { lock.unlock() }; return done }
}
func waitUntil(_ seconds: Double, _ condition: () -> Bool) -> Bool {
    let until = ProcessInfo.processInfo.systemUptime + seconds
    while !condition() {
        if ProcessInfo.processInfo.systemUptime > until { return false }
        usleep(1_000)
    }
    return true
}
switch args[1] {
case "stop":
    emit((input() as! [String]).map { HaejoLive.isStopText($0) })
case "runstop":
    // HaejoLive.Run alone: the menu is a private pipe, the helper a socketpair.
    let scenario = args[2]
    let epoch = String(repeating: "a", count: 32)
    var ends: [Int32] = [0, 0]
    precondition(pipe(&ends) == 0)
    let reader = ends[0], writer = ends[1]
    _ = fcntl(writer, F_SETFL, fcntl(writer, F_GETFL) | O_NONBLOCK)
    _ = fcntl(writer, F_SETNOSIGPIPE, 1)
    _ = fcntl(reader, F_SETFL, fcntl(reader, F_GETFL) | O_NONBLOCK)
    let run = HaejoLive.Run(epoch: epoch, menuOut: writer)
    var pair: [Int32] = [0, 0]
    precondition(socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0)
    var one: Int32 = 1
    _ = setsockopt(pair[0], SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
    _ = fcntl(pair[1], F_SETFL, O_NONBLOCK)
    precondition(run.adopt(helper: pair[0]))
    // FIONREAD = _IOR('f', 127, int); the C macro is not imported into Swift.
    func buffered() -> Int { var count: Int32 = 0; _ = ioctl(reader, UInt(0x4004_667F), &count); return Int(count) }
    func drain() -> [UInt8] {
        var out: [UInt8] = [], chunk = [UInt8](repeating: 0, count: 65536)
        while true {
            let count = read(reader, &chunk, chunk.count)
            if count > 0 { out += chunk[0..<count] } else { return out }
        }
    }
    func helperEnd() -> String {
        var byte: UInt8 = 0
        let count = recv(pair[1], &byte, 1, 0)
        return count == 0 ? "eof" : (count < 0 && errno == EAGAIN ? "open" : "data")
    }
    /// Complete lines (blank filler lines dropped) as state/reason, and the
    /// number of bytes after the last newline (a frame cut short).
    func summary(_ bytes: [UInt8]) -> [String: Any] {
        let cut = bytes.lastIndex(of: 0x0A).map { bytes.count - $0 - 1 } ?? bytes.count
        let whole = bytes.prefix(bytes.count - cut).split(separator: 0x0A).map { line -> String in
            guard let object = try? JSONSerialization.jsonObject(with: Data(line)) as? [String: Any] else { return "malformed" }
            return "\(object["state"] ?? "?")/\(object["reason"] ?? "?")"
        }
        return ["lines": whole, "trailing": cut]
    }
    let pad = String(repeating: "p", count: 8000)
    let preview: [String: Any] = ["epoch": epoch, "state": "preview", "reason": "target_preview", "pad": pad]
    let held: [String: Any] = ["epoch": epoch, "state": "held", "reason": "needs_clarification", "pad": pad]
    let card: [String: Any] = ["epoch": epoch, "state": "confirm", "reason": "awaiting_confirmation", "token": String(repeating: "7", count: 32)]
    var out: [String: Any] = [:]
    /// The menu stops reading: the pipe is filled, then 1000 bytes are freed,
    /// so `frame` is written in part and its writer holds the menu lock.
    func blockWith(_ frame: [String: Any]) -> Box {
        let block = [UInt8](repeating: 0x0A, count: 4096)
        var capacity = 0
        while true { let count = write(writer, block, block.count); if count > 0 { capacity += count } else { break } }
        var room = [UInt8](repeating: 0, count: 1000)
        precondition(read(reader, &room, 1000) == 1000)
        let box = Box()
        Thread { box.set(run.sendMenu(frame)) }.start()
        out["blocked"] = waitUntil(5) { buffered() == capacity } && !box.finished
        return box
    }
    func drainUntil(_ seconds: Double, _ box: Box?, _ marker: String?) -> [UInt8] {
        var bytes: [UInt8] = []
        _ = waitUntil(seconds) {
            bytes += drain()
            let seen = marker.map { String(decoding: bytes, as: UTF8.self).contains($0) } ?? true
            return seen && (box?.finished ?? true)
        }
        return bytes + drain()
    }
    switch scenario {
    case "blocked_preview":
        let box = blockWith(preview)
        out["stop"] = run.userStop()
        out["returned_while_blocked"] = !box.finished
        out["helper"] = helperEnd()
        out["helper_allowed"] = run.helperAllowed
        var late: [Int32] = [0, 0]
        precondition(socketpair(AF_UNIX, SOCK_STREAM, 0, &late) == 0)
        out["adopt_after"] = run.adopt(helper: late[0])
        close(late[0]); close(late[1])
        var bytes = drainUntil(5, box, "user_stop")
        // Written by the stuck writer itself as it let go, not at exit.
        out["stop_before_settle"] = String(decoding: bytes, as: UTF8.self).contains("user_stop")
        out["sent"] = box.result
        out["outcome_after"] = run.sendMenu(held)
        run.abort("terminated")
        run.settleMenu()
        bytes += drain()
        out.merge(summary(bytes)) { $1 }
    case "blocked_outcome":
        let box = blockWith(held)
        out["stop"] = run.userStop()
        out["returned_while_blocked"] = !box.finished
        out["helper"] = helperEnd()
        out["helper_allowed"] = run.helperAllowed
        let bytes = drainUntil(5, box, nil)
        out["sent"] = box.result
        out.merge(summary(bytes + drain())) { $1 }
    case "never_drained":
        let box = blockWith(preview)
        out["stop"] = run.userStop()
        out["helper"] = helperEnd()
        // Nobody reads: the writer gives up after its own bounded patience.
        out["writer_gave_up"] = waitUntil(15) { box.finished } && !box.result
        run.settleMenu()
        let bytes = drain()
        out["user_stop_anywhere"] = String(decoding: bytes, as: UTF8.self).contains("user_stop")
        out.merge(summary(bytes)) { $1 }
    case "free", "free_after_act":
        if scenario == "free_after_act" { run.noteAct("click") }
        out["stop"] = run.userStop()
        out["helper"] = helperEnd()
        out.merge(summary(drain())) { $1 }
    case "act_after_stop":
        out["stop"] = run.userStop()
        run.noteAct("set_value")
        let act = Array("{\"type\":\"act\"}\n".utf8)
        out["act_write"] = send(pair[0], act, act.count, 0)
        out["helper"] = helperEnd()
        out.merge(summary(drain())) { $1 }
    case "abort_then_stop":
        run.abort("terminated")
        out["stop"] = run.userStop()
        out.merge(summary(drain())) { $1 }
    case "outcome_then_stop":
        out["sent"] = run.sendMenu(held)
        out["stop"] = run.userStop()
        out["helper"] = helperEnd()
        out.merge(summary(drain())) { $1 }
    case "stop_then_outcome":
        out["stop"] = run.userStop()
        out["outcome_after"] = run.sendMenu(held)
        out["card_after"] = run.sendMenu(card)
        run.abort("terminated")
        out.merge(summary(drain())) { $1 }
    default:
        exit(2)
    }
    emit(out)
case "run":
    let env = ProcessInfo.processInfo.environment
    let directive = HaejoLive.Directive(bundle: args[3], pid: Int32(args[4])!, windowID: UInt32(args[5])!, epoch: args[6])
    let behaviour = env["HARNESS_HELPER"] ?? "ok"
    let blockAt = Int(env["HARNESS_BLOCK_OBSERVE"] ?? "") ?? 0
    let barrier = env["HARNESS_BARRIER"] ?? ""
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
        var pair: [Int32] = [0, 0]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0 else { return nil }
        let mine = pair[1]
        helpers.enter()
        Thread {
            // Left only after the eof record and close below (every exit).
            defer { helpers.leave() }
            var buffer = Data()
            var observations = 0
            while let message = readJSONLine(mine, &buffer) {
                record(["request": message])
                var reply: [String: Any] = ["type": "error", "error": "unexpected", "effect": "not_started"]
                switch message["type"] as? String ?? "" {
                case "ping":
                    reply = ["type": "pong", "trusted": true,
                             "capabilities": ["observe", "act", "session.window_scope", "live.v1", "session.release_targets"]]
                case "observe":
                    observations += 1
                    if observations == blockAt {
                        // The slow observation: held until the test says so,
                        // or until the launcher shuts this connection down.
                        record(["observe_entered": observations])
                        let until = ProcessInfo.processInfo.systemUptime + 60
                        var peek: UInt8 = 0
                        var revoked = false
                        while !FileManager.default.fileExists(atPath: barrier)
                                && ProcessInfo.processInfo.systemUptime < until {
                            if recv(mine, &peek, 1, MSG_PEEK | MSG_DONTWAIT) == 0 { revoked = true; break }
                            usleep(2_000)
                        }
                        if revoked {
                            record(["observe_revoked": observations]); record(["eof": true]); close(mine); return
                        }
                        record(["observe_released": observations])
                    }
                    let items = (try? JSONSerialization.jsonObject(with: Data((env["HARNESS_ITEMS"] ?? "[]").utf8))) ?? [Any]()
                    reply = ["type": "observation", "obs_id": "o\(observations)", "tree": "",
                             "live": ["epoch": message["live_epoch"] ?? "", "pid": message["live_pid"] ?? 0,
                                      "window_id": message["window_scope_id"] ?? 0, "window_frame": [0, 0, 100, 100],
                                      "complete": true, "items": items] as [String: Any]]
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
import json, os, socket, sys
scenario = json.load(open(os.environ['HARNESS_SCENARIO']))
path = scenario['report']
report = {'pid': os.getpid(), 'menu': [], 'replies': [], 'eof': False}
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
        for _ in range(step.get('times', 1)):
            sys.stdout.write(step['say'] + '\n')
        sys.stdout.flush()
    elif 'wait_eof' in step:
        report['waiting'] = True; save()
        sys.stdin.read()
        report['eof'] = True
    save()
report['done'] = True
save()
'''


def frame(**fields):
    return json.dumps({'epoch': EPOCH, **fields}, ensure_ascii=False)


PING = {'type': 'ping'}
OBSERVE = {'type': 'observe', 'target': BUNDLE, 'window_scope_id': WINDOW, 'require_window': True}
RELEASE = {'type': 'release_targets'}
TOKEN = '7' * 32
AMOUNT_FRAME, SUBMIT_FRAME = [10, 20, 100, 24], [120, 20, 50, 24]
ITEMS = [{'index': 3, 'role': 'AXTextField', 'identifier': 'haejo-live-food-amount', 'label': '식비 금액',
          'frame': AMOUNT_FRAME, 'focused': False, 'enabled': True, 'binding': 'c' * 64, 'value': '8000'},
         {'index': 4, 'role': 'AXButton', 'identifier': 'haejo-live-food-submit', 'label': '제출',
          'frame': SUBMIT_FRAME, 'focused': False, 'enabled': True, 'binding': 'd' * 64, 'value': ''}]
SET_CARD = {'epoch': EPOCH, 'state': 'confirm', 'reason': 'awaiting_confirmation', 'kind': 'set_amount',
            'token': TOKEN, 'label': '식비 금액', 'amount': 12000, 'previous': 8000, 'row': 1,
            'target_frame': AMOUNT_FRAME, 'window_frame': [0, 0, 100, 100]}
SUBMIT_CARD = {**SET_CARD, 'kind': 'submit', 'reason': 'awaiting_demo_submit', 'amount': 8000,
               'target_frame': SUBMIT_FRAME}
del SUBMIT_CARD['previous']
SET_VALUE = {'type': 'act', 'obs_id': 'o2', 'target': BUNDLE, 'window_scope_id': WINDOW,
             'action': {'name': 'set_value', 'element_index': 3, 'value': '12000'}, 'live_binding': 'c' * 64}
CLICK = {'type': 'act', 'obs_id': 'o2', 'target': BUNDLE, 'window_scope_id': WINDOW,
         'action': {'name': 'click', 'element_index': 4}, 'live_binding': 'd' * 64}
UTTERANCE = '두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마'
STOPPED = {'epoch': EPOCH, 'state': 'stopped', 'reason': 'user_stop'}
# A valid preview Python may send, about 600 bytes on the wire.
BIG_PREVIEW = frame(state='preview', reason='target_preview', label='p' * 500)
PIPE_CAPACITY = 65536

# Accepted by the launcher; every one must be a stop for Python too.
ACCEPTED = sorted(_STOP) + [
    'Stop', 'STOP', ' 멈춰 ', '멈춰.', '멈춰!', '그만 .', 'stop!',
    '멈춰 줘', '멈춰 주세요', '그만해 줘', '잠깐 멈춰', '중단해 주세요', '그만 해 주 세 요', ' 중지 해줘 ',
    '정지해 줘!', '중단해 주세요.', '멈춰 요 .']
# Never taken by the launcher (Python still decides them).
REFUSED = ['', ' ', '멈춰?', '안 멈춰', '멈추지 마', '멈추지마', '그만두지마',
           'stop it', 'stopp', 'sto p', '멈춰멈춰', 'x멈춰', '멈춰x', '멈춰..', '멈춰!!', '\t멈춰', '멈춰\n',
           # (A U+FEFF never gets here: jsonObject refuses the whole frame.)
           '멈춰' + chr(0x200B), chr(0x3000) + '멈춰', '멈춰' + chr(0xA0),
           unicodedata.normalize('NFD', '멈춰'), chr(0xFF53) + 'top', '스톱 해',
           '금액 멈춰', '멈춰 그리고 제출해', '중단하지 말고 계속해', '두 번째 줄 금액을 5만 원',
           # Spaced forms: single ASCII spaces between precomposed syllables only.
           '멈춰  줘', '멈춰\t줘', '멈춰' + chr(0xA0) + '줘', '멈춰' + chr(0x3000) + '줘', '멈춰' + chr(0x200B) + '줘',
           unicodedata.normalize('NFD', '멈춰 줘'), '"멈춰 줘"', "'그만'", '멈춰 줘?', '멈춰 줘..', '멈춰 줘!!',
           '멈춰. 줘', '멈춰, 줘', '멈춰 1', '안 멈춰 줘', '멈추지 말아 줘', '그만두지 마', '잠깐', '잠깐 멈춰 줘',
           '멈춰 제출해', '그만해 줘 그만해 줘', 'st op', 's top', 'S T O P', 'stop 줘', '멈춰 x', 'x 멈춰']
# Python reads these as a stop too, but the launcher's surface stays stricter.
PYTHON_ONLY = ['멈춰?', '멈춰..', '멈춰  줘', '멈춰\t줘', '"멈춰"', 'sto p', '멈춰' + chr(0x3000) + '줘']


class Lines:
    """Bounded line reads on a raw fd: select, then os.read, own buffer."""

    def __init__(self, fd):
        self.fd, self.buffer, self.eof = fd, b'', False

    def _fill(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        ready, _, _ = select.select([self.fd], [], [], remaining)
        if not ready:
            raise TimeoutError
        chunk = os.read(self.fd, 65536)
        if chunk:
            self.buffer += chunk
        else:
            self.eof = True

    def line(self, timeout=10):
        deadline = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            if self.eof:
                return None
            self._fill(deadline)
        line, self.buffer = self.buffer.split(b'\n', 1)
        return line

    def rest(self, timeout=10):
        """Every remaining whole line until EOF, and any bytes left unterminated."""
        deadline = time.monotonic() + timeout
        while not self.eof:
            self._fill(deadline)
        *whole, tail = self.buffer.split(b'\n')
        self.buffer = b''
        return whole, tail


def buffered(fd):
    count = array.array('i', [0])
    fcntl.ioctl(fd, termios.FIONREAD, count)
    return count[0]


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class LauncherFastStop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-stop-')
        base = Path(cls.folder.name)
        main = base / 'main.swift'
        main.write_text('import Foundation\nimport Darwin\nimport Security\n'
                        'func modelTimeout(_ raw: Any?) -> Double? { 1 }\n'
                        + section('let allowedTypes:', '// MARK: - Socket plumbing')
                        + section('func readJSONLine(', '// MARK: - Environment')
                        + section('// MARK: - Live directive', '// MARK: - End of live directive')
                        + HARNESS)
        cls.binary = base / 'harness'
        command = [SWIFTC, '-target', swift_target()]
        if os.path.isdir(SDK):
            command += ['-sdk', SDK]
        subprocess.run(command + [str(main), str(ROOT / 'SigningPolicy.swift'), '-o', str(cls.binary)],
                       check=True, capture_output=True, timeout=600)
        cls.child = base / 'fake-python'
        cls.child.write_text('#!' + sys.executable + ' -I\n' + FAKE_CHILD)
        cls.child.chmod(0o700)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    # -- the predicate -----------------------------------------------------

    def stop_text(self, texts):
        result = subprocess.run([str(self.binary), 'stop'], input=json.dumps(texts).encode(),
                                capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        return json.loads(result.stdout)

    def test_stop_vocabulary_equals_python_and_the_panel(self):
        words = re.findall(r'"([^"]+)"', section('static let stopWords', '.map { Array($0.utf8) })'))
        self.assertEqual(len(words), len(set(words)))
        self.assertEqual(set(_STOP), set(words))
        panel = (ROOT / 'setup/LiveController.swift').read_text()
        start = panel.index('    static let stopWords: Set<String> = [')
        self.assertEqual(set(_STOP), set(re.findall(r'"([^"]+)"', panel[start:panel.index(']', start)])))

    def test_accepted_surface_forms_are_a_strict_subset_of_python_stops(self):
        self.assertEqual([True] * len(ACCEPTED), self.stop_text(ACCEPTED))
        for text in ACCEPTED + PYTHON_ONLY:
            self.assertEqual('stop', classify(text, final=True).kind, text)
        self.assertEqual([False] * len(PYTHON_ONLY), self.stop_text(PYTHON_ONLY))

    def test_only_a_whole_stop_word_is_taken(self):
        self.assertEqual([False] * len(REFUSED), self.stop_text(REFUSED))

    # -- HaejoLive.Run under menu backpressure ---------------------------------

    def run_stop(self, scenario, timeout=30):
        result = subprocess.run([str(self.binary), 'runstop', scenario], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        return json.loads(result.stdout)

    def test_stop_revokes_the_helper_while_the_menu_lock_is_held(self):
        r = self.run_stop('blocked_preview')
        self.assertTrue(r['blocked'], 'precondition: a preview is stuck mid-frame holding the menu lock')
        self.assertTrue(r['stop'])
        self.assertTrue(r['returned_while_blocked'], 'the stop waited for the menu')
        self.assertEqual('eof', r['helper'], 'helper connection shut down before the menu moved')
        self.assertFalse(r['helper_allowed'])
        self.assertFalse(r['adopt_after'], 'no helper connection after the stop')
        # The frame in progress finishes whole; the stop's frame follows it,
        # once; nothing after (no outcome, no abort frame), nothing cut short.
        self.assertTrue(r['sent'])
        self.assertTrue(r['stop_before_settle'], 'the stop frame waited for launcher exit')
        self.assertFalse(r['outcome_after'])
        self.assertEqual(['preview/target_preview', 'stopped/user_stop'], r['lines'])
        self.assertEqual(0, r['trailing'])

    def test_an_outcome_already_being_written_stands_alone(self):
        r = self.run_stop('blocked_outcome')
        self.assertTrue(r['blocked'])
        self.assertFalse(r['stop'], 'the outcome claimed the menu first')
        self.assertTrue(r['returned_while_blocked'])
        self.assertEqual('open', r['helper'])
        self.assertTrue(r['helper_allowed'])
        self.assertTrue(r['sent'])
        self.assertEqual(['held/needs_clarification'], r['lines'])
        self.assertEqual(0, r['trailing'])

    def test_a_menu_that_never_reads_gets_no_frame_appended_to_a_cut_one(self):
        r = self.run_stop('never_drained')
        self.assertTrue(r['blocked'])
        self.assertTrue(r['stop'])
        self.assertEqual('eof', r['helper'])
        self.assertTrue(r['writer_gave_up'], 'the stuck writer is bounded')
        self.assertFalse(r['user_stop_anywhere'])
        self.assertEqual([], r['lines'])
        self.assertEqual(1000, r['trailing'], 'only the cut preview, nothing appended')

    def test_unblocked_stop_reports_stopped_or_unknown_after_an_act(self):
        r = self.run_stop('free')
        self.assertEqual((True, 'eof', ['stopped/user_stop'], 0), (r['stop'], r['helper'], r['lines'], r['trailing']))
        r = self.run_stop('free_after_act')
        self.assertEqual((True, 'eof', ['unknown/user_stop'], 0), (r['stop'], r['helper'], r['lines'], r['trailing']))

    def test_an_act_after_the_stop_cannot_reach_the_helper(self):
        r = self.run_stop('act_after_stop')
        self.assertTrue(r['stop'])
        self.assertLess(r['act_write'], 0)
        self.assertEqual('eof', r['helper'])
        self.assertEqual(['stopped/user_stop'], r['lines'])

    def test_one_terminal_frame_whatever_comes_first(self):
        self.assertEqual((True, ['error/terminated']), tuple(map(self.run_stop('abort_then_stop').get, ('stop', 'lines'))))
        r = self.run_stop('outcome_then_stop')
        self.assertEqual((True, False, 'open', ['held/needs_clarification']),
                         (r['sent'], r['stop'], r['helper'], r['lines']))
        r = self.run_stop('stop_then_outcome')
        self.assertEqual((True, False, False, ['stopped/user_stop']),
                         (r['stop'], r['outcome_after'], r['card_after'], r['lines']))

    # -- runs ----------------------------------------------------------------

    def start_run(self, steps, block_observe=0, helper='ok'):
        work = Path(tempfile.mkdtemp(prefix='haejo-live-stop-run-'))
        self.addCleanup(shutil.rmtree, work, True)
        report, log, barrier = work / 'report.json', work / 'helper.jsonl', work / 'release'
        (work / 'scenario.json').write_text(json.dumps({'report': str(report), 'steps': steps}))
        env = {'HOME': str(work), 'LANG': 'C', 'HARNESS_SCENARIO': str(work / 'scenario.json'),
               'HARNESS_HELPER_LOG': str(log), 'HARNESS_HELPER': helper, 'HARNESS_ITEMS': json.dumps(ITEMS),
               'HARNESS_BLOCK_OBSERVE': str(block_observe), 'HARNESS_BARRIER': str(barrier)}
        proc = subprocess.Popen([str(self.binary), 'run', str(self.child), BUNDLE, str(PID), str(WINDOW), EPOCH],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)

        def stop():
            barrier.touch()
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            for stream in (proc.stdin, proc.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            pid = (self.read_json(report) or {}).get('pid')
            if pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        self.addCleanup(stop)
        return proc, Lines(proc.stdout.fileno()), report, log, barrier

    def wait_for(self, predicate, timeout=10, what='condition'):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.01)
        self.fail(what + ' not reached')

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
        except (OSError, ValueError):
            return []

    def logged(self, log, key):
        return any(key in e for e in self.helper_log(log))

    def child_gone(self, pid):
        def gone():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
            return False
        return self.wait_for(gone, 4, 'Python exit')

    def next_frame(self, lines, timeout=10):
        try:
            line = lines.line(timeout)
        except TimeoutError:
            self.fail('no menu frame within %s s' % timeout)
        self.assertIsNotNone(line, 'menu output ended')
        return json.loads(line)

    @staticmethod
    def send(proc, line):
        proc.stdin.write((line + '\n').encode()); proc.stdin.flush()

    def finish(self, proc, lines, barrier, code):
        """Open the barrier, then take the exit and every remaining menu frame."""
        barrier.touch()
        try:
            # Read to EOF first: the launcher may still be writing to the menu.
            whole, tail = lines.rest(15)
            self.assertEqual(code, proc.wait(timeout=10))
        except (subprocess.TimeoutExpired, TimeoutError):
            self.fail('launcher did not finish')
        self.assertEqual(b'', tail, 'a frame cut short')
        return [json.loads(line) for line in whole]

    def acts(self, log):
        return [e['request'] for e in self.helper_log(log) if e.get('request', {}).get('type') == 'act']

    def test_stop_behind_a_pending_final_answers_before_the_observation_ends(self):
        # R2's raw-wire case: the first final's observe is slow; Python would
        # show a stale card and only then read the second final. Spaced and
        # polite forms take the same path as the bare word.
        for stop in ('멈춰', ' 그만해 줘 ', '멈춰 주세요.', '잠깐 멈춰!'):
            with self.subTest(stop=stop):
                steps = [{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE}, {'helper': RELEASE},
                         {'say': json.dumps(SET_CARD, ensure_ascii=False)}, {'read_menu': True}]
                proc, lines, report, log, barrier = self.start_run(steps, block_observe=1)
                self.send(proc, frame(type='final', text=UTTERANCE))
                self.wait_for(lambda: self.logged(log, 'observe_entered'), what='observe entered')
                pid = self.read_json(report)['pid']
                self.send(proc, frame(type='final', text=stop))
                self.assertEqual(STOPPED, self.next_frame(lines))
                # Answered while the helper still held the observation, and the
                # helper saw its connection shut down while holding it.
                self.wait_for(lambda: self.logged(log, 'observe_revoked'), 5, 'helper revoked during the observe')
                self.assertFalse(self.logged(log, 'observe_released'), 'the stop waited for the observation')
                self.assertEqual([], self.finish(proc, lines, barrier, 75),
                                 'no stale card or second terminal after the stop')
                self.assertTrue(self.child_gone(pid))
                self.assertEqual([json.loads(frame(type='final', text=UTTERANCE))], self.read_json(report)['menu'],
                                 'the stop itself never needed Python')
                self.assertEqual([], self.acts(log))

    def test_stop_while_the_menu_output_is_full(self):
        # Python's previews fill the menu's pipe; nobody reads it. The stop
        # must still shut the helper down at once, and the menu then gets
        # every whole preview followed by exactly one stopped.
        # About 1.5 pipes: more than the menu pipe holds, little enough that
        # Python's own output pipe never stops it before the observe.
        count = 3 * PIPE_CAPACITY // (2 * len(BIG_PREVIEW.encode()))
        steps = [{'read_menu': True}, {'helper': PING}, {'say': BIG_PREVIEW, 'times': count},
                 {'helper': OBSERVE}, {'read_menu': True}]
        proc, lines, report, log, barrier = self.start_run(steps, block_observe=1)
        fd = proc.stdout.fileno()
        self.send(proc, frame(type='final', text=UTTERANCE))
        self.wait_for(lambda: self.logged(log, 'observe_entered'), what='observe entered')
        self.wait_for(lambda: buffered(fd) >= PIPE_CAPACITY, what='menu output full')
        self.send(proc, frame(type='final', text='그만'))
        self.wait_for(lambda: self.logged(log, 'observe_revoked'), 5, 'helper revoked during the observe')
        self.assertGreaterEqual(buffered(fd), PIPE_CAPACITY, 'the menu output was still unread')
        self.assertFalse(self.logged(log, 'observe_released'))
        out = self.finish(proc, lines, barrier, 75)
        self.assertEqual(STOPPED, out[-1])
        self.assertTrue(all(f['state'] == 'preview' for f in out[:-1]), [f['state'] for f in out])
        self.assertLessEqual(len(out) - 1, count)
        self.assertEqual([], self.acts(log))

    def test_stop_during_a_preview_observation_before_any_final(self):
        steps = [{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE},
                 {'say': frame(state='preview', reason='target_preview')}, {'read_menu': True}]
        proc, lines, report, log, barrier = self.start_run(steps, block_observe=1)
        self.send(proc, frame(type='partial', text='두 번째 줄 금액을'))
        self.wait_for(lambda: self.logged(log, 'observe_entered'), what='observe entered')
        self.send(proc, frame(type='final', text='그만'))
        self.assertEqual(STOPPED, self.next_frame(lines))
        self.wait_for(lambda: self.logged(log, 'observe_revoked'), 5, 'helper revoked during the observe')
        self.assertEqual([], self.finish(proc, lines, barrier, 75))
        self.assertEqual([], self.acts(log))

    def test_stop_after_the_card_but_before_the_act_is_stopped_and_no_act_follows(self):
        # Confirmed, Python's fresh observation pending: no act was written.
        steps = [{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE}, {'helper': RELEASE},
                 {'say': json.dumps(SET_CARD, ensure_ascii=False)}, {'read_menu': True}, {'helper': OBSERVE},
                 {'helper': SET_VALUE}, {'say': frame(state='verified', reason='readback_matched')}]
        proc, lines, report, log, barrier = self.start_run(steps, block_observe=2)
        self.send(proc, frame(type='final', text='금액 만이천원으로 바꿔'))
        self.assertEqual(SET_CARD, self.next_frame(lines))
        self.send(proc, frame(type='confirm', token=TOKEN))
        self.wait_for(lambda: self.logged(log, 'observe_entered'), what='observe entered')
        self.send(proc, frame(type='final', text='stop'))
        self.assertEqual(STOPPED, self.next_frame(lines))
        self.wait_for(lambda: self.logged(log, 'observe_revoked'), 5, 'helper revoked during the observe')
        self.assertEqual([], self.finish(proc, lines, barrier, 75), 'no late verified')
        self.assertEqual([], self.acts(log), 'the act never reached the helper')

    def test_stop_after_a_possible_act_is_unknown(self):
        steps = [{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE}, {'helper': RELEASE},
                 {'say': json.dumps(SUBMIT_CARD, ensure_ascii=False)}, {'read_menu': True}, {'helper': OBSERVE},
                 {'helper': CLICK}, {'say': frame(state='dispatched', reason='click_sent')}]
        proc, lines, report, log, barrier = self.start_run(steps, helper='silent_act')
        self.send(proc, frame(type='final', text='제출해'))
        self.assertEqual(SUBMIT_CARD, self.next_frame(lines))
        self.send(proc, frame(type='confirm', token=TOKEN))
        self.wait_for(lambda: self.acts(log), what='act at the helper')
        pid = self.read_json(report)['pid']
        self.send(proc, frame(type='final', text='중단'))
        self.assertEqual({'epoch': EPOCH, 'state': 'unknown', 'reason': 'user_stop'}, self.next_frame(lines))
        self.assertEqual([], self.finish(proc, lines, barrier, 75), 'no late dispatched after unknown')
        self.assertEqual(1, len(self.acts(log)))
        self.wait_for(lambda: self.logged(log, 'eof'), 5, 'helper connection ended')
        self.assertTrue(self.child_gone(pid))

    def test_a_first_final_stop_with_python_idle_still_goes_to_python(self):
        steps = [{'helper': PING}, {'read_menu': True}, {'say': json.dumps(STOPPED)}]
        proc, lines, report, log, barrier = self.start_run(steps)
        self.wait_for(lambda: (self.read_json(report) or {}).get('replies'), what='ping answered')
        self.send(proc, frame(type='final', text='멈춰'))
        self.assertEqual([STOPPED], self.finish(proc, lines, barrier, 0))
        self.assertEqual([json.loads(frame(type='final', text='멈춰'))], self.read_json(report)['menu'])

    def test_partials_and_other_text_are_never_taken_and_reach_python(self):
        cases = [('partial', '멈춰'), ('partial', '그만해 줘'), ('final', '멈추지 마'), ('final', '멈춰  줘'), ('final', '멈춰 그리고 제출해'), ('final', '멈춰?')]
        for kind, text in cases:
            with self.subTest(kind=kind, text=text):
                steps = [{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE}, {'read_menu': True},
                         {'say': frame(state='held', reason='superseded')}]
                proc, lines, report, log, barrier = self.start_run(steps, block_observe=1)
                self.send(proc, frame(type='final', text=UTTERANCE))
                self.wait_for(lambda: self.logged(log, 'observe_entered'), what='observe entered')
                self.send(proc, frame(type=kind, text=text))
                # Python reads it only after the observation is released.
                self.wait_for(lambda: len((self.read_json(report) or {}).get('menu', [])) == 1, what='first final read')
                barrier.touch()
                self.assertEqual({'epoch': EPOCH, 'state': 'held', 'reason': 'superseded'}, self.next_frame(lines))
                self.assertEqual([], self.finish(proc, lines, barrier, 0))
                self.assertEqual(text, self.read_json(report)['menu'][1]['text'])
                self.assertTrue(self.logged(log, 'observe_released'))
                self.assertFalse(self.logged(log, 'observe_revoked'))

    def test_a_stop_after_pythons_outcome_changes_nothing(self):
        held = frame(state='held', reason='needs_clarification')
        steps = [{'read_menu': True}, {'helper': PING}, {'say': held}, {'read_menu': True}, {'wait_eof': True}]
        proc, lines, report, log, barrier = self.start_run(steps)
        self.send(proc, frame(type='final', text='음'))
        self.assertEqual(json.loads(held), self.next_frame(lines))
        self.send(proc, frame(type='final', text='멈춰'))
        self.wait_for(lambda: (self.read_json(report) or {}).get('waiting'), what='Python read the stop')
        proc.stdin.close()
        self.assertEqual([], self.finish(proc, lines, barrier, 0), 'no second terminal')
        self.assertEqual('멈춰', self.read_json(report)['menu'][1]['text'])

    def test_signal_after_the_stop_adds_no_frame(self):
        steps = [{'read_menu': True}, {'helper': PING}, {'helper': OBSERVE}, {'read_menu': True}]
        proc, lines, report, log, barrier = self.start_run(steps, block_observe=1)
        self.send(proc, frame(type='final', text=UTTERANCE))
        self.wait_for(lambda: self.logged(log, 'observe_entered'), what='observe entered')
        self.send(proc, frame(type='final', text='정지'))
        self.assertEqual(STOPPED, self.next_frame(lines))
        try:
            proc.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        self.assertEqual([], self.finish(proc, lines, barrier, 75))


class StopPathSource(unittest.TestCase):
    def test_the_fast_stop_spawns_nothing_and_needs_a_busy_python(self):
        relay = section('        // Menu → Python.', '        // Python → menu.')
        self.assertRegex(relay, r'\n {20}if frame\["type"\] as\? String == "final", '
                                r'HaejoLive\.isStopText\(frame\["text"\] as\? String \?\? ""\),\n'
                                r' {23}consent\.hasFinal \|\| state\.helperBusy \{\n'
                                r' {24}consent\.withhold\(\)\n'
                                r' {24}if state\.userStop\(\) \{ return \}\n')
        user_stop = section('        func userStop() -> Bool {', '        /// Before the launcher exits')
        for banned in ('Thread', 'DispatchQueue', 'killpg', 'kill(-1', 'kill(0', 'menuLock.lock('):
            self.assertNotIn(banned, user_stop)
        # Revocation precedes any menu work inside the stop.
        self.assertLess(user_stop.index('shutdown(helperFD, SHUT_RDWR)'), user_stop.index('flushPendingTerminal()'))


if __name__ == '__main__':
    unittest.main()
