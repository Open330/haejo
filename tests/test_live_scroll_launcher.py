"""Haejo Live vertical scroll at the launcher boundary, executed headless.

Compiles the launcher's OWN source (the unchanged vetted() schema, frame I/O
and the whole live section) with a small harness, then drives the live Gate,
Consent and pythonReply directly, and HaejoLive.run end to end against a fake
in-process helper and a fake Python child. Synthetic data only: no signed app,
helper, screen, AX, input, model or network.
"""
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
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


def section(start, end):
    return SOURCE[SOURCE.index(start):SOURCE.index(end)]


HARNESS = r'''
let args = CommandLine.arguments
func input() -> Any { try! JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) }
func emit(_ value: Any) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .fragmentsAllowed])
    FileHandle.standardOutput.write(data + Data([0x0A]))
}
let fixed = HaejoLive.Directive(bundle: "com.example.live", pid: 4242, windowID: 77, epoch: String(repeating: "a", count: 32))
switch args[1] {
case "gate":
    final class Clock: @unchecked Sendable {
        let lock = NSLock(); var now = 1000.0
        func read() -> Double { lock.lock(); defer { lock.unlock() }; return now }
    }
    let clock = Clock()
    let consent = HaejoLive.Consent(clock: { clock.read() })
    let gate = HaejoLive.Gate(fixed, consent: consent)
    emit((input() as! [[String: Any]]).map { step -> Any in
        if step["final"] != nil { consent.noteFinal(); return ["withheld": consent.isWithheld] }
        if let card = step["card"] as? [String: Any] { consent.noteCard(card); return ["withheld": consent.isWithheld] }
        if let token = step["confirm"] as? String {
            let valid = consent.checkConfirm(token)
            if valid { consent.approve(token) }
            return ["confirm": valid]
        }
        if let seconds = step["advance"] as? Double {
            clock.lock.lock(); clock.now += seconds; clock.lock.unlock(); return ["advanced": seconds]
        }
        if step["caps"] != nil { return ["caps": gate.launcherCapabilities] }
        if let frame = step["allowed"] as? [String: Any] { return ["allowed": consent.replyAllowed(frame)] }
        if let reply = step["reply"] as? [Any] {
            return ["accepted": gate.accept(to: reply[0] as! String, reply[1] as! [String: Any])]
        }
        switch gate.admit(step["request"] as! [String: Any]) {
        case .forward(let message): return ["forward": message]
        case .refuse(let code): return ["refuse": code]
        }
    })
case "python":
    emit((input() as! [String]).map { HaejoLive.pythonReply(Data($0.utf8), epoch: fixed.epoch) != nil })
case "target":
    emit((input() as! [[Any]]).map { pair -> Any in
        HaejoLive.scrollTarget(pair[0] as! String, from: Int64(pair[1] as! Int)).map { Int($0) } ?? NSNull()
    })
case "run":
    let env = ProcessInfo.processInfo.environment
    let directive = HaejoLive.Directive(bundle: args[3], pid: Int32(args[4])!, windowID: UInt32(args[5])!, epoch: args[6])
    let behaviour = env["HARNESS_HELPER"] ?? "scroll"
    let recordLock = NSLock()
    let logPath = env["HARNESS_HELPER_LOG"]!
    @Sendable func record(_ object: [String: Any]) {
        recordLock.lock(); defer { recordLock.unlock() }
        let fd = open(logPath, O_WRONLY | O_APPEND | O_CREAT, 0o600)
        let data = try! JSONSerialization.data(withJSONObject: object) + Data([0x0A])
        data.withUnsafeBytes { _ = write(fd, $0.baseAddress!, data.count) }
        close(fd)
    }
    let positions = (env["HARNESS_POSITIONS"] ?? "420").split(separator: ",").map { Int($0)! }
    let connect: @Sendable () -> Int32? = {
        var pair: [Int32] = [0, 0]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0 else { return nil }
        let mine = pair[1]
        Thread {
            var buffer = Data()
            var observations = 0
            while let message = readJSONLine(mine, &buffer) {
                record(["request": message])
                var reply: [String: Any] = ["type": "error", "error": "unexpected", "effect": "not_started"]
                switch message["type"] as? String ?? "" {
                case "ping":
                    var caps = ["observe", "act", "live.v1", "session.window_scope", "session.release_targets"]
                    if behaviour != "old" { caps.append("live.scroll_v1") }
                    reply = ["type": "pong", "trusted": true, "capabilities": caps]
                case "observe":
                    observations += 1
                    let position = positions[min(observations - 1, positions.count - 1)]
                    var live: [String: Any] = ["epoch": message["live_epoch"] ?? "", "pid": message["live_pid"] ?? 0,
                                               "window_id": message["window_scope_id"] ?? 0,
                                               "window_frame": [0, 25, 1280, 875], "complete": false, "items": [Any]()]
                    if message["live_scroll"] as? Bool == true {
                        live["scroll"] = ["status": "ready", "index": 17, "frame": [0, 77, 1280, 823],
                                          "position": position, "binding": String(repeating: "b", count: 64)]
                    }
                    reply = ["type": "observation", "obs_id": "o\(observations)", "tree": "", "live": live]
                case "act":
                    let verified = behaviour != "dispatched"
                    reply = ["type": "acted", "action": "scroll_vertical", "obs_id": message["obs_id"] ?? "",
                             "unverified": !verified,
                             "live": ["epoch": message["live_epoch"] ?? "", "kind": "scroll",
                                      "outcome": verified ? "verified" : "dispatched"]]
                case "release_targets":
                    reply = ["type": "targets_released", "observation_invalidated": true]
                default: break
                }
                writeJSONLine(mine, reply)
            }
            close(mine)
        }.start()
        return pair[0]
    }
    var environment = HaejoLive.environment(env)
    environment["HARNESS_SCENARIO"] = env["HARNESS_SCENARIO"]!
    exit(HaejoLive.run(directive, python: args[2], environment: environment, connect: connect,
                       helperPeer: { _ in ["pid": 1, "pid_version": 1] }))
default:
    exit(2)
}
'''

FAKE_CHILD = r'''
import json, os, socket, sys
scenario = json.load(open(os.environ['HARNESS_SCENARIO']))
path = scenario['report']
report = {'menu': [], 'replies': []}
def save():
    with open(path + '.tmp', 'w') as stream:
        json.dump(report, stream)
    os.replace(path + '.tmp', path)
helper = socket.socket(fileno=3)
channel = helper.makefile('rw', encoding='utf-8', newline='\n')
for step in scenario['steps']:
    if 'read_menu' in step:
        line = sys.stdin.readline()
        if not line:
            break
        report['menu'].append(json.loads(line))
    elif 'helper' in step:
        channel.write(json.dumps(step['helper']) + '\n'); channel.flush()
        line = channel.readline()
        report['replies'].append(json.loads(line) if line else None)
    elif 'say' in step:
        sys.stdout.write(step['say'] + '\n'); sys.stdout.flush()
    save()
save()
'''

TOKEN = '7' * 32
BIND = 'b' * 64
AREA = [0, 77, 1280, 823]
WINDOW_FRAME = [0, 25, 1280, 875]
PING = {'type': 'ping'}
OBSERVE = {'type': 'observe', 'target': BUNDLE, 'window_scope_id': WINDOW, 'require_window': True}
SCROLL_OBSERVE = {**OBSERVE, 'live_scroll': True}
SCROLL_CAPS = ['observe', 'act', 'live.v1', 'session.window_scope', 'session.release_targets', 'live.scroll_v1']
R2_CAPS = SCROLL_CAPS[:-1]
READY = {'status': 'ready', 'index': 17, 'frame': AREA, 'position': 420, 'binding': BIND}
CARD = {'epoch': EPOCH, 'state': 'confirm', 'reason': 'awaiting_scroll_confirmation', 'kind': 'scroll',
        'token': TOKEN, 'direction': 'down', 'scroll_from': 420, 'scroll_to': 520,
        'window_frame': WINDOW_FRAME, 'target_frame': AREA}
ACT = {'type': 'act', 'obs_id': 'o2', 'target': BUNDLE, 'window_scope_id': WINDOW,
       'action': {'name': 'scroll_vertical', 'element_index': 17, 'to': 520}, 'live_binding': BIND}
VERIFIED = {'epoch': EPOCH, 'state': 'verified', 'kind': 'scroll', 'reason': 'scroll_matched',
            'direction': 'down', 'scroll_from': 420, 'scroll_to': 520}
UNKNOWN = {'epoch': EPOCH, 'state': 'unknown', 'kind': 'scroll', 'reason': 'dispatch_unknown'}
ACTED = {'type': 'acted', 'action': 'scroll_vertical', 'obs_id': 'o2', 'unverified': False,
         'live': {'epoch': EPOCH, 'outcome': 'verified', 'kind': 'scroll'}}
# R2 amount path, for cross-approval checks.
AMOUNT_FRAME = [10, 20, 100, 24]
ITEMS = [{'index': 3, 'role': 'AXTextField', 'identifier': 'haejo-live-food-amount', 'label': '식비 금액',
          'frame': AMOUNT_FRAME, 'focused': False, 'enabled': True, 'binding': 'c' * 64, 'value': '8000'}]
SET_CARD = {'epoch': EPOCH, 'state': 'confirm', 'reason': 'awaiting_confirmation', 'kind': 'set_amount',
            'token': TOKEN, 'label': '식비 금액', 'amount': 12000, 'previous': 8000, 'row': 1,
            'target_frame': AMOUNT_FRAME, 'window_frame': [0, 0, 100, 100]}
SET_VALUE = {'type': 'act', 'obs_id': 'o2', 'target': BUNDLE, 'window_scope_id': WINDOW,
             'action': {'name': 'set_value', 'element_index': 3, 'value': '12000'}, 'live_binding': 'c' * 64}


def with_(base, **changes):
    out = dict(base)
    for key, value in changes.items():
        if value is KeyError:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def req(request):
    return {'request': request}


def reply(type_, body):
    return {'reply': [type_, body]}


def pong(caps=SCROLL_CAPS):
    return [req(PING), reply('ping', {'type': 'pong', 'trusted': True, 'capabilities': caps})]


def live(area=READY, **changes):
    block = {'epoch': EPOCH, 'pid': PID, 'window_id': WINDOW, 'window_frame': WINDOW_FRAME,
             'complete': False, 'items': [], 'scroll': area}
    return with_(block, **changes)


def scroll_observation(obs, area=READY, **changes):
    return reply('observe', {'type': 'observation', 'obs_id': obs, 'live': live(area, **changes)})


def scrolled(obs, scroll=READY):
    return [req(SCROLL_OBSERVE), scroll_observation(obs, scroll)]


def complete_observation(obs, items=ITEMS):
    body = {'epoch': EPOCH, 'pid': PID, 'window_id': WINDOW, 'window_frame': [0, 0, 1, 1],
            'complete': True, 'items': items}
    return [req(OBSERVE), reply('observe', {'type': 'observation', 'obs_id': obs, 'live': body})]


RELEASED = [req({'type': 'release_targets'}),
            reply('release_targets', {'type': 'targets_released', 'observation_invalidated': True})]


def approved(card=CARD, fresh=READY, before=READY):
    """pong with live.scroll_v1, final, ready scroll observe o1, release, the
    card, the menu's confirm, then a fresh ready scroll observe o2."""
    return [*pong(), {'final': True}, *scrolled('o1', before), *RELEASED,
            {'card': card}, {'confirm': TOKEN}, *scrolled('o2', fresh)]


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class LiveScrollLauncher(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-scroll-')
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

    def call(self, mode, payload):
        result = subprocess.run([str(self.binary), mode], input=json.dumps(payload).encode(),
                                capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        return json.loads(result.stdout)

    def gate(self, steps):
        return self.call('gate', steps)

    def last(self, steps):
        return self.gate(steps)[-1]

    # -- arithmetic ----------------------------------------------------------

    def test_targets_are_fixed_clamped_and_never_noop(self):
        cases = [['top', 420], ['bottom', 420], ['up', 420], ['down', 420], ['up', 50], ['down', 950],
                 ['top', 0], ['bottom', 1000], ['up', 0], ['down', 1000], ['top', 1], ['bottom', 999],
                 ['down', -1], ['up', 1001], ['page', 420], ['Down', 420], ['', 420]]
        self.assertEqual([0, 1000, 320, 520, 0, 1000, None, None, None, None, 0, 1000,
                          None, None, None, None, None], self.call('target', cases))

    # -- capabilities and the private flag -----------------------------------

    def test_capability_follows_the_helper_and_old_helpers_keep_r2(self):
        out = self.gate([{'caps': True}, *pong(), {'caps': True}])
        self.assertEqual(['live_launcher_v1'], out[0]['caps'], 'nothing before a pong')
        self.assertEqual(['live_launcher_v1', 'live_scroll_v1'], out[3]['caps'])
        out = self.gate([*pong(R2_CAPS), {'caps': True}, req(SCROLL_OBSERVE)])
        self.assertEqual(['live_launcher_v1'], out[2]['caps'])
        self.assertEqual({'refuse': 'scroll_not_supported'}, out[3])
        # A later pong without it retires it for the run; one with it never revives.
        out = self.gate([*pong(), *pong(R2_CAPS), {'caps': True}, *pong(), {'caps': True}, req(SCROLL_OBSERVE)])
        self.assertEqual(['live_launcher_v1'], out[4]['caps'])
        self.assertEqual(['live_launcher_v1'], out[7]['caps'])
        self.assertEqual({'refuse': 'scroll_not_supported'}, out[8])
        # Before any pong the flag is refused, never forwarded.
        self.assertEqual({'refuse': 'scroll_not_supported'}, self.last([req(SCROLL_OBSERVE)]))
        # R2 still works on an old helper: ordinary observe, no flag added.
        out = self.gate([*pong(R2_CAPS), req(OBSERVE)])
        self.assertNotIn('live_scroll', out[2]['forward'])

    def test_flag_is_restored_only_on_a_pinned_observe(self):
        out = self.gate([*pong(), req(SCROLL_OBSERVE)])
        self.assertEqual({**SCROLL_OBSERVE, 'live_epoch': EPOCH, 'live_pid': PID}, out[2]['forward'])
        out = self.gate([*pong(), req(OBSERVE)])
        self.assertEqual({**OBSERVE, 'live_epoch': EPOCH, 'live_pid': PID}, out[2]['forward'])
        bad = [with_(SCROLL_OBSERVE, live_scroll=False), with_(SCROLL_OBSERVE, live_scroll=1),
               with_(SCROLL_OBSERVE, live_scroll='true'), with_(SCROLL_OBSERVE, live_scroll=None),
               with_(SCROLL_OBSERVE, live_scroll=[True]), with_(SCROLL_OBSERVE, target='com.example.other'),
               with_(SCROLL_OBSERVE, window_scope_id=78), with_(SCROLL_OBSERVE, live_binding=BIND),
               with_(SCROLL_OBSERVE, mode='tree_full'), with_(SCROLL_OBSERVE, live_scroll_extra=True),
               with_(PING, live_scroll=True), {'type': 'release_targets', 'live_scroll': True},
               with_(ACT, live_scroll=True), {**OBSERVE, 'live_scroll': True, 'type': 'probe'}]
        for request in bad:
            with self.subTest(request=request):
                self.assertIn('refuse', self.last([*pong(), req(request)]))
        # vetted() itself is untouched: the flag is unknown there.
        self.assertIn('refuse', self.last([req({**OBSERVE, 'live_scroll_v1': True})]))

    # -- dedicated observation shape -----------------------------------------

    def test_dedicated_observation_shape_is_exact(self):
        for status in ['none', 'ambiguous', 'nested', 'covered', 'unreadable', 'incomplete', 'not_front']:
            with self.subTest(status=status):
                self.assertEqual({'accepted': True},
                                 self.last([*pong(), *scrolled('o1', {'status': status})]))
        self.assertEqual({'accepted': True}, self.last([*pong(), *scrolled('o1')]))
        bad_scroll = [None, {}, {'status': 'ready'}, {'status': 'pointer'}, {'status': 'none', 'index': 1},
                      with_(READY, extra=1), with_(READY, label='x'), with_(READY, index=True),
                      with_(READY, index=1.5), with_(READY, index=-1), with_(READY, index=100000),
                      with_(READY, index='17'), with_(READY, position=1001), with_(READY, position=-1),
                      with_(READY, position=420.0), with_(READY, position=True), with_(READY, position=False),
                      with_(READY, binding='B' * 64), with_(READY, binding='b' * 63), with_(READY, binding=1),
                      with_(READY, frame=[0, 0, 0, 10]), with_(READY, frame=[0, 0, 10]),
                      with_(READY, frame=[0, 0, True, 10]), with_(READY, status=KeyError),
                      with_(READY, index=KeyError), with_(READY, binding=KeyError), 'ready', ['ready']]
        for scroll in bad_scroll:
            with self.subTest(scroll=scroll):
                self.assertEqual({'accepted': False}, self.last([*pong(), *scrolled('o1', scroll)]))
        bad_live = [{'complete': True}, {'items': [ITEMS[0]]}, {'complete': 0}, {'window_frame': KeyError},
                    {'window_frame': [0, 0, 0, 0]}, {'extra': 1}, {'items': KeyError}, {'epoch': 'b' * 32},
                    {'scroll': KeyError}]
        for change in bad_live:
            with self.subTest(change=change):
                self.assertEqual({'accepted': False},
                                 self.last([*pong(), req(SCROLL_OBSERVE), scroll_observation('o1', READY, **change)]))
        # Ready needs an obs_id; an ordinary observation never carries a scroll block.
        self.assertEqual({'accepted': False}, self.last([*pong(), req(SCROLL_OBSERVE), reply(
            'observe', {'type': 'observation', 'live': live()})]))
        self.assertEqual({'accepted': False}, self.last([*pong(), req(OBSERVE), reply(
            'observe', {'type': 'observation', 'obs_id': 'o1', 'live': with_(live(), complete=True, items=ITEMS)})]))
        self.assertEqual({'accepted': False}, self.last([*pong(), req(OBSERVE), scroll_observation('o1')]))

    # -- the one approved act ------------------------------------------------

    def test_happy_path_forwards_the_original_act_once(self):
        out = self.gate([*approved(), req(ACT), req(with_(ACT, obs_id='o3'))])
        self.assertEqual([False] * 2, [out[i]['withheld'] for i in (2, 7)])
        self.assertEqual({'confirm': True}, out[8])
        expected = {**ACT, 'live_epoch': EPOCH, 'live_pid': PID}
        self.assertEqual(expected, out[11]['forward'])
        self.assertEqual({'name': 'scroll_vertical', 'element_index': 17, 'to': 520}, out[11]['forward']['action'])
        self.assertEqual({'refuse': 'live_act_limit'}, out[12], 'one act, never a second')
        # Even after another approved-looking sequence the count holds.
        self.assertEqual({'refuse': 'live_act_limit'},
                         self.last([*approved(), req(ACT), reply('act', ACTED), *scrolled('o3'),
                                    req(with_(ACT, obs_id='o3'))]))
        for direction, to in (('top', 0), ('bottom', 1000), ('up', 320)):
            card = with_(CARD, direction=direction, scroll_to=to)
            act = with_(ACT, action={'name': 'scroll_vertical', 'element_index': 17, 'to': to})
            with self.subTest(direction=direction):
                self.assertIn('forward', self.last([*approved(card), req(act)]))

    def test_act_must_match_card_area_and_fresh_observation(self):
        def act(**action):
            return with_(ACT, action={'name': 'scroll_vertical', 'element_index': 17, 'to': 520, **action})
        refused = {
            'to another legal target': (approved(), act(to=1000), 'live_confirmation_required'),
            'to illegal from 420': (approved(), act(to=530), 'live_action_refused'),
            'to equal to from': (approved(), act(to=420), 'live_action_refused'),
            'to out of range': (approved(), act(to=1001), 'live_action_refused'),
            'to as float': (approved(), act(to=520.0), 'live_action_refused'),
            'to as bool': (approved(), act(to=True), 'live_action_refused'),
            'other index': (approved(), act(element_index=18), 'live_confirmation_required'),
            'extra action key': (approved(), act(direction='down'), 'live_action_refused'),
            'expect key': (approved(), with_(ACT, expect={'role': 'AXScrollArea'}), 'live_action_refused'),
            'click deadline': (approved(), with_(ACT, click_deadline_uptime=1.0), 'live_action_refused'),
            'other binding': (approved(), with_(ACT, live_binding='e' * 64), 'live_confirmation_required'),
            'bad binding': (approved(), with_(ACT, live_binding='B' * 64), 'live_binding_required'),
            'no binding': (approved(), with_(ACT, live_binding=KeyError), 'live_binding_required'),
            'stale obs': (approved(), with_(ACT, obs_id='o1'), 'live_observation_required'),
            'unpinned': (approved(), with_(ACT, target='com.example.other'), 'live_action_refused'),
            'moved since card': (approved(fresh=with_(READY, position=430)), with_(ACT), 'live_action_refused'),
            'rebound since card': (approved(fresh=with_(READY, binding='e' * 64)), ACT, 'live_confirmation_required'),
            'reframed since card': (approved(fresh=with_(READY, frame=[0, 80, 1280, 820])), ACT,
                                    'live_confirmation_required'),
            'other area index': (approved(fresh=with_(READY, index=18)), act(element_index=18),
                                 'live_confirmation_required'),
            'fresh not ready': (approved(fresh={'status': 'covered'}), ACT, 'live_observation_required'),
            'released after fresh': (approved() + RELEASED, ACT, 'live_observation_required'),
        }
        for name, (steps, request, code) in refused.items():
            with self.subTest(name):
                self.assertEqual({'refuse': code}, self.last([*steps, req(request)]))
        # The position moved and the act follows it legally: still the card's to,
        # so refused by consent, not by arithmetic.
        steps = approved(fresh=with_(READY, position=430))
        self.assertEqual({'refuse': 'live_confirmation_required'},
                         self.last([*steps, req(act(to=530))]))
        # Observation before the approval, or an expired card, never authorizes.
        early = [*pong(), {'final': True}, *scrolled('o1'), *RELEASED, {'card': CARD},
                 req(SCROLL_OBSERVE), {'confirm': TOKEN}, scroll_observation('o2'), req(ACT)]
        self.assertEqual({'refuse': 'live_confirmation_required'}, self.last(early))
        self.assertEqual({'refuse': 'live_confirmation_required'},
                         self.last([*approved(), {'advance': 31.0}, req(ACT)]))
        # Speech after the card withholds for good.
        steps = approved()
        steps.insert(steps.index({'confirm': TOKEN}), {'final': True})
        self.assertEqual({'refuse': 'live_confirmation_required'}, self.last([*steps, req(ACT)]))

    def test_card_is_checked_against_the_ready_area(self):
        withheld = {
            'wrong to': with_(CARD, scroll_to=530),
            'another direction': with_(CARD, direction='up'),
            'from not observed': with_(CARD, scroll_from=430, scroll_to=530),
            'frame not observed': with_(CARD, target_frame=[0, 80, 1280, 820]),
            'amount': with_(CARD, amount=12000), 'label': with_(CARD, label='본문'), 'row': with_(CARD, row=1),
            'previous': with_(CARD, previous=1), 'number': with_(CARD, number=1),
            'no window frame': with_(CARD, window_frame=KeyError), 'no target frame': with_(CARD, target_frame=KeyError),
            'other reason': with_(CARD, reason='awaiting_confirmation'), 'from as bool': with_(CARD, scroll_from=True),
            'to as float': with_(CARD, scroll_to=520.0), 'bad direction': with_(CARD, direction='page'),
        }
        for name, card in withheld.items():
            with self.subTest(name):
                out = self.gate([*pong(), {'final': True}, *scrolled('o1'), *RELEASED, {'card': card}])
                self.assertEqual({'withheld': True}, out[-1])
        # A no-op card at an end, a card with no ready area, or after a refusal.
        at_top = with_(READY, position=0)
        self.assertEqual({'withheld': True}, self.last([*pong(), {'final': True}, *scrolled('o1', at_top),
                                                        {'card': with_(CARD, direction='top', scroll_from=0, scroll_to=0)}]))
        self.assertEqual({'withheld': True}, self.last([*pong(), {'final': True}, *complete_observation('o1'),
                                                        {'card': CARD}]))
        self.assertEqual({'withheld': True}, self.last([*pong(), {'final': True}, *scrolled('o1'),
                                                        *scrolled('o2', {'status': 'ambiguous'}), {'card': CARD}]))
        self.assertEqual({'withheld': True}, self.last([*pong(), *scrolled('o1'), {'card': CARD}]),
                         'no final, no card')

    # -- no authority spillover ----------------------------------------------

    def test_neither_path_authorizes_the_other(self):
        # A ready-but-incomplete scroll observation never backs set_value/click.
        click = {'type': 'act', 'obs_id': 'o2', 'target': BUNDLE, 'window_scope_id': WINDOW,
                 'action': {'name': 'click', 'element_index': 17}, 'live_binding': BIND}
        for request in (SET_VALUE, click):
            with self.subTest(request=request['action']['name']):
                self.assertEqual({'refuse': 'live_observation_required'}, self.last([*approved(), req(request)]))
        # A scroll card never approves a set_value even on a complete observation.
        steps = [*pong(), {'final': True}, *scrolled('o1'), *RELEASED, {'card': CARD}, {'confirm': TOKEN},
                 *complete_observation('o2'), req(SET_VALUE)]
        self.assertEqual({'refuse': 'live_confirmation_required'}, self.last(steps))
        # An amount card never approves a scroll, on either observation kind.
        amount = [*pong(), {'final': True}, *complete_observation('o1'), *scrolled('o0'), *RELEASED,
                  {'card': SET_CARD}, {'confirm': TOKEN}]
        out = self.gate(amount)
        self.assertEqual({'withheld': False}, out[[i for i, s in enumerate(amount) if 'card' in s][0]])
        self.assertEqual({'refuse': 'live_confirmation_required'},
                         self.last([*amount, *scrolled('o2'), req(ACT)]))
        self.assertEqual({'refuse': 'live_observation_required'},
                         self.last([*amount, *complete_observation('o2'), req(ACT)]))
        # An old helper: the scroll act is refused outright.
        old = [*pong(R2_CAPS), {'final': True}, req(ACT)]
        self.assertEqual({'refuse': 'scroll_not_supported'}, self.last(old))

    # -- helper reply and Python's verified frame ----------------------------

    def test_helper_reply_and_python_verified_frame(self):
        steps = [*approved(), req(ACT)]
        ok = self.gate([*steps, reply('act', ACTED), {'allowed': VERIFIED}, {'allowed': UNKNOWN},
                        {'allowed': with_(VERIFIED, scroll_to=1000)},
                        {'allowed': {'epoch': EPOCH, 'state': 'verified', 'reason': 'readback_matched',
                                     'amount': 12000}}])
        self.assertEqual([{'accepted': True}, {'allowed': True}, {'allowed': True}, {'allowed': False},
                          {'allowed': False}], ok[-5:])
        dispatched = with_(ACTED, unverified=True, live={'epoch': EPOCH, 'outcome': 'dispatched', 'kind': 'scroll'})
        out = self.gate([*steps, reply('act', dispatched), {'allowed': VERIFIED}, {'allowed': UNKNOWN}])
        self.assertEqual([{'accepted': True}, {'allowed': False}, {'allowed': True}], out[-3:])
        errors = [{'type': 'error', 'error': 'target_changed', 'effect': 'not_started'},
                  {'type': 'error', 'error': 'x', 'effect': 'unknown',
                   'live': {'epoch': EPOCH, 'outcome': 'unknown', 'kind': 'scroll'}}]
        for body in errors:
            with self.subTest(body=body):
                out = self.gate([*steps, reply('act', body), {'allowed': VERIFIED}])
                self.assertEqual([{'accepted': True}, {'allowed': False}], out[-2:])
        bad = [with_(ACTED, unverified=True), with_(ACTED, unverified=0), with_(ACTED, obs_id='o1'),
               with_(ACTED, action='set_value'), with_(ACTED, extra=1), with_(ACTED, unverified=KeyError),
               with_(ACTED, live={'epoch': EPOCH, 'outcome': 'verified', 'kind': 'set_amount'}),
               with_(ACTED, live={'epoch': 'b' * 32, 'outcome': 'verified', 'kind': 'scroll'}),
               with_(ACTED, live={'epoch': EPOCH, 'outcome': 'verified', 'kind': 'scroll', 'position': 520}),
               {'type': 'error', 'error': 'x', 'effect': 'unknown',
                'live': {'epoch': EPOCH, 'outcome': 'verified', 'kind': 'scroll'}},
               {'type': 'observation'}]
        for body in bad:
            with self.subTest(body=body):
                self.assertEqual({'accepted': False}, self.last([*steps, reply('act', body)]))
        # No scroll act: a scroll verified is never allowed.
        self.assertEqual({'allowed': False}, self.last([*approved(), {'allowed': VERIFIED}]))

    def test_python_reply_scroll_frames(self):
        good = [CARD, VERIFIED, UNKNOWN, with_(CARD, direction='top', scroll_to=0),
                with_(CARD, direction='bottom', scroll_to=1000), with_(CARD, direction='up', scroll_to=320),
                with_(CARD, direction='up', scroll_from=50, scroll_to=0),
                {'epoch': EPOCH, 'state': 'held', 'kind': 'scroll', 'reason': 'scroll_area_ambiguous'},
                {'epoch': EPOCH, 'state': 'held', 'kind': 'scroll', 'reason': 'already_at_bottom'},
                {'epoch': EPOCH, 'state': 'error', 'kind': 'scroll', 'reason': 'scroll_incomplete'},
                {'epoch': EPOCH, 'state': 'stopped', 'kind': 'scroll', 'reason': 'user_stop'},
                {'epoch': EPOCH, 'state': 'held', 'reason': 'scroll_not_supported'}]
        bad = [with_(CARD, label='본문'), with_(CARD, amount=1), with_(CARD, previous=1), with_(CARD, row=1),
               with_(CARD, number=1), with_(CARD, reference='0' * 64), with_(CARD, scroll_to=530),
               with_(CARD, direction='top', scroll_from=0, scroll_to=0), with_(CARD, token=KeyError),
               with_(CARD, window_frame=KeyError), with_(CARD, scroll_from=True), with_(CARD, scroll_to=520.5),
               with_(CARD, scroll_from=1001, scroll_to=1000), with_(CARD, direction='page'),
               with_(CARD, reason='awaiting_confirmation'), with_(VERIFIED, reason='readback_matched'),
               with_(VERIFIED, target_frame=AREA), with_(VERIFIED, direction=KeyError),
               with_(UNKNOWN, direction='down'), with_(UNKNOWN, reason='helper_unavailable'),
               with_(UNKNOWN, state='dispatched'), with_(UNKNOWN, state='located', reason='located_amount'),
               {'epoch': EPOCH, 'state': 'held', 'kind': 'scroll', 'reason': 'scroll_area_none', 'label': 'x'},
               {'epoch': EPOCH, 'state': 'held', 'kind': 'scroll', 'reason': 'scroll_matched'},
               {'epoch': EPOCH, 'state': 'held', 'reason': 'scroll_matched'},
               {'epoch': EPOCH, 'state': 'verified', 'reason': 'readback_matched', 'kind': 'set_amount',
                'amount': 1, 'scroll_to': 1},
               {'epoch': EPOCH, 'state': 'held', 'reason': 'x', 'direction': 'down'}]
        out = self.call('python', [json.dumps(f, ensure_ascii=False) for f in good + bad])
        self.assertEqual([True] * len(good), out[:len(good)])
        for frame_, accepted in zip(bad, out[len(good):]):
            with self.subTest(frame=frame_):
                self.assertFalse(accepted)

    # -- end to end ----------------------------------------------------------

    def start_run(self, steps, helper='scroll', positions='420'):
        work = Path(tempfile.mkdtemp(prefix='haejo-live-scroll-run-'))
        self.addCleanup(shutil.rmtree, work, True)
        report, log = work / 'report.json', work / 'helper.jsonl'
        (work / 'scenario.json').write_text(json.dumps({'report': str(report), 'steps': steps}))
        env = {'HOME': str(work), 'LANG': 'C', 'HARNESS_SCENARIO': str(work / 'scenario.json'),
               'HARNESS_HELPER_LOG': str(log), 'HARNESS_HELPER': helper, 'HARNESS_POSITIONS': positions}
        proc = subprocess.Popen([str(self.binary), 'run', str(self.child), BUNDLE, str(PID), str(WINDOW), EPOCH],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

        def stop():
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()
        self.addCleanup(stop)
        return proc, report, log

    @staticmethod
    def until_act(card=CARD):
        wire_act = {k: v for k, v in ACT.items()}
        return [{'read_menu': True}, {'helper': PING}, {'helper': SCROLL_OBSERVE},
                {'helper': {'type': 'release_targets'}}, {'say': json.dumps(card)}, {'read_menu': True},
                {'helper': SCROLL_OBSERVE}, {'helper': wire_act}]

    def speak_and_confirm(self, proc):
        proc.stdin.write((json.dumps({'epoch': EPOCH, 'type': 'final', 'text': '아래로 조금 스크롤해 줘'},
                                     ensure_ascii=False) + '\n').encode())
        proc.stdin.flush()
        card = json.loads(proc.stdout.readline())
        proc.stdin.write((json.dumps({'epoch': EPOCH, 'type': 'confirm', 'token': TOKEN}) + '\n').encode())
        proc.stdin.flush()
        return card

    def test_run_end_to_end_one_scroll(self):
        proc, report, log = self.start_run(self.until_act() + [{'helper': with_(ACT, obs_id='o3')},
                                                               {'say': json.dumps(VERIFIED)}])
        self.assertEqual(CARD, self.speak_and_confirm(proc))
        self.assertEqual(0, proc.wait(timeout=20))
        self.assertEqual([VERIFIED], [json.loads(l) for l in proc.stdout.read().decode().splitlines()])
        self.assertNotIn('스크롤', proc.stderr.read().decode())
        r = json.loads(report.read_text())
        pong_, first, released, fresh, acted, second = r['replies']
        self.assertEqual(['live_launcher_v1', 'live_scroll_v1'], pong_['launcher_capabilities'])
        self.assertEqual(READY, first['live']['scroll'])
        self.assertEqual(ACTED, acted)
        self.assertEqual({'type': 'error', 'error': 'live_act_limit', 'effect': 'not_started'}, second)
        requests = [json.loads(l)['request'] for l in log.read_text().splitlines()]
        observes = [m for m in requests if m['type'] == 'observe']
        self.assertEqual([True, True], [m.get('live_scroll') for m in observes])
        acts = [m for m in requests if m['type'] == 'act']
        self.assertEqual([{**ACT, 'live_epoch': EPOCH, 'live_pid': PID}], acts)

    def test_run_old_helper_keeps_r2_and_never_sees_the_flag(self):
        proc, report, log = self.start_run([{'helper': PING}, {'helper': SCROLL_OBSERVE}], helper='old')
        self.assertEqual(0, proc.wait(timeout=20))
        r = json.loads(report.read_text())
        self.assertEqual(['live_launcher_v1'], r['replies'][0]['launcher_capabilities'])
        self.assertEqual({'type': 'error', 'error': 'scroll_not_supported', 'effect': 'not_started'},
                         r['replies'][1])
        requests = [json.loads(l)['request'] for l in log.read_text().splitlines()]
        self.assertEqual(['ping', 'ping'], [m['type'] for m in requests])

    def test_run_refuses_python_verified_after_helper_dispatched(self):
        proc, report, log = self.start_run(self.until_act() + [{'say': json.dumps(VERIFIED)}], helper='dispatched')
        self.speak_and_confirm(proc)
        self.assertEqual(75, proc.wait(timeout=20))
        out = [json.loads(l) for l in proc.stdout.read().decode().splitlines()]
        self.assertEqual([{'epoch': EPOCH, 'state': 'unknown', 'reason': 'python_frame_refused'}], out)

    def test_run_moved_bar_after_approval_never_reaches_the_helper(self):
        proc, report, log = self.start_run(self.until_act(), positions='420,430')
        self.speak_and_confirm(proc)
        self.assertEqual(0, proc.wait(timeout=20))
        r = json.loads(report.read_text())
        self.assertEqual({'type': 'error', 'error': 'live_action_refused', 'effect': 'not_started'},
                         r['replies'][-1])
        requests = [json.loads(l)['request'] for l in log.read_text().splitlines()]
        self.assertNotIn('act', [m['type'] for m in requests])


if __name__ == '__main__':
    unittest.main()
