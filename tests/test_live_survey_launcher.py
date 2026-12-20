"""Haejo Live read-only survey frames at the launcher boundary, headless.

Compiles the launcher's own live section with a small harness and checks the
closed kind:survey reply shape in HaejoLive.pythonReply, then runs
HaejoLive.run with a fake Python child that only writes frames (no helper is
ever connected). Synthetic data only: no app, screen, AX, input or network.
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
case "python":
    emit((input() as! [String]).map { HaejoLive.pythonReply(Data($0.utf8), epoch: fixed.epoch) != nil })
case "integer":
    // Each input is one raw JSON value; read in the full signed range and the
    // coordinate range. nil (JSON null) means refused.
    let full = Int64.min...Int64.max
    emit((input() as! [String]).map { raw -> [Any] in
        let value = (try! JSONSerialization.jsonObject(with: Data(("[" + raw + "]").utf8)) as! [Any])[0]
        return [HaejoLive.integer(value, full).map { NSNumber(value: $0) } ?? NSNull(),
                HaejoLive.integer(value, -1_000_000...1_000_000).map { NSNumber(value: $0) } ?? NSNull()]
    })
case "swift":
    // Values built in Swift, not parsed: the same rules, no trap on any of them.
    let full = Int64.min...Int64.max
    let values: [(String, Any)] = [
        ("int64_max", NSNumber(value: Int64.max)), ("int64_min", NSNumber(value: Int64.min)),
        ("uint64_2p63", NSNumber(value: UInt64(1) << 63)), ("uint64_max", NSNumber(value: UInt64.max)),
        ("uint64_small", NSNumber(value: UInt64(5))), ("uint32_max", NSNumber(value: UInt32.max)),
        ("int_minus_one", NSNumber(value: -1)), ("swift_int", 42), ("swift_uint_max", UInt.max),
        ("cf_true", kCFBooleanTrue as Any), ("cf_false", kCFBooleanFalse as Any),
        ("ns_true", NSNumber(value: true)), ("double_one", NSNumber(value: 1.0)), ("double_half", 0.5),
        ("float_one", NSNumber(value: Float(1))), ("double_inf", Double.infinity), ("double_nan", Double.nan),
        ("double_big", 1e19), ("decimal_one", NSDecimalNumber(string: "1")),
        ("decimal_2p64", NSDecimalNumber(string: "18446744073709551616")), ("string", "5"), ("null", NSNull()),
    ]
    var out: [String: Any] = [:]
    for (name, value) in values {
        out[name] = HaejoLive.integer(value, full).map { NSNumber(value: $0) } ?? NSNull()
    }
    out["absent"] = HaejoLive.integer(nil, full).map { NSNumber(value: $0) } ?? NSNull()
    emit(out)
case "run":
    let directive = HaejoLive.Directive(bundle: args[3], pid: Int32(args[4])!, windowID: UInt32(args[5])!, epoch: args[6])
    var environment = HaejoLive.environment(ProcessInfo.processInfo.environment)
    environment["HARNESS_FRAMES"] = ProcessInfo.processInfo.environment["HARNESS_FRAMES"]!
    // No helper exists: any helper request would fail closed.
    exit(HaejoLive.run(directive, python: args[2], environment: environment, connect: { nil },
                       helperPeer: { _ in nil }))
default:
    exit(2)
}
'''

# Writes the given frames to the menu, then waits (bounded) for EOF.
FAKE_CHILD = r'''
import json, os, select, sys
for line in json.load(open(os.environ['HARNESS_FRAMES'])):
    sys.stdout.write(line + '\n'); sys.stdout.flush()
select.select([sys.stdin], [], [], 5)
'''

COUNTS = {'button': 5, 'link': 2, 'search': 1, 'text': 3, 'checkbox': 0, 'radio': 0, 'popup': 1}
WINDOW_FRAME = [0, 25, 1280, 875]
COUNTED = {'epoch': EPOCH, 'state': 'surveyed', 'kind': 'survey', 'reason': 'survey_counted',
           'counts': COUNTS, 'ordered': ['button', 'link', 'search', 'text', 'popup'], 'window_frame': WINDOW_FRAME}
MARKS = [[1, 40, 120, 80, 24], [3, 130, 120, 80, 24], [5, 40, 300, 96, 24]]
MARKED = {**COUNTED, 'reason': 'survey_marked', 'mark_kind': 'button', 'marks': MARKS}
EMPTY = {**COUNTED, 'counts': dict.fromkeys(COUNTS, 0), 'ordered': []}


def with_(base, **changes):
    out = dict(base)
    for key, value in changes.items():
        if value is KeyError:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def bare(state, reason):
    return {'epoch': EPOCH, 'state': state, 'kind': 'survey', 'reason': reason}


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class LiveSurveyLauncher(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-survey-')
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

    def accepted(self, frames):
        lines = [f if isinstance(f, str) else json.dumps(f, ensure_ascii=False) for f in frames]
        result = subprocess.run([str(self.binary), 'python'], input=json.dumps(lines).encode(),
                                capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        return json.loads(result.stdout)

    def assert_each(self, frames, expected):
        for frame_, ok in zip(frames, self.accepted(frames)):
            with self.subTest(frame=frame_):
                self.assertIs(expected, ok)

    def test_valid_survey_frames(self):
        one_mark = with_(MARKED, mark_kind='popup', marks=[[1, 0, 25, 4, 4]])
        twelve = with_(MARKED, counts={**COUNTS, 'button': 200},
                       marks=[[n, 10 + 20 * n, 100, 16, 16] for n in range(1, 13)])
        touching = with_(MARKED, marks=[[1, 40, 120, 80, 24], [2, 120, 120, 80, 24], [3, 40, 144, 80, 24]])
        edge = with_(MARKED, marks=[[2, 1276, 896, 4, 4]])
        self.assert_each([COUNTED, MARKED, EMPTY, one_mark, twelve, touching, edge,
                          with_(COUNTED, ordered=['popup']), with_(COUNTED, ordered=[]),
                          with_(COUNTED, window_frame=[-1280, -25, 1280, 875]),
                          bare('held', 'snapshot_incomplete'), bare('held', 'survey_none'),
                          bare('held', 'survey_order_unclear'), bare('stopped', 'user_stop'),
                          bare('error', 'helper_unavailable')], True)

    def test_shape_is_closed(self):
        foreign = {'label': '확인', 'value': '1', 'amount': 1, 'previous': 1, 'row': 1, 'number': 1,
                   'reference': '0' * 64, 'token': '7' * 32, 'target_frame': [1, 2, 3, 4], 'direction': 'down',
                   'scroll_from': 1, 'scroll_to': 2, 'total': 12, 'pointer': 1}
        frames = [with_(COUNTED, **{key: value}) for key, value in foreign.items()]
        frames += [with_(MARKED, **{key: value}) for key, value in foreign.items()]
        frames += [with_(COUNTED, counts=KeyError), with_(COUNTED, ordered=KeyError),
                   with_(COUNTED, window_frame=KeyError), with_(COUNTED, mark_kind='button'),
                   with_(COUNTED, marks=MARKS), with_(MARKED, marks=KeyError), with_(MARKED, mark_kind=KeyError),
                   with_(COUNTED, reason='survey_marked'), with_(MARKED, reason='survey_counted'),
                   with_(COUNTED, reason='located_amount'), with_(COUNTED, epoch='b' * 32),
                   with_(COUNTED, kind=KeyError), with_(COUNTED, kind='locate'), with_(COUNTED, state='verified'),
                   with_(COUNTED, state='located'), with_(COUNTED, state='preview'), with_(COUNTED, state='held')]
        self.assert_each(frames, False)

    def test_counts_and_ordered(self):
        bad_counts = [dict(COUNTS, button=201), dict(COUNTS, button=-1), dict(COUNTS, button=5.0),
                      dict(COUNTS, button=True), dict(COUNTS, button='5'), dict(COUNTS, button=None),
                      {k: v for k, v in COUNTS.items() if k != 'radio'}, dict(COUNTS, image=1),
                      dict(COUNTS, Button=5), [5, 2, 1, 3, 0, 0, 1], 'button']
        frames = [with_(COUNTED, counts=c) for c in bad_counts]
        bad_ordered = [['link', 'button'], ['button', 'button'], ['checkbox'], ['image'], ['Button'],
                       [1], [None], 'button', {'button': 1}, ['button', 'link', 'search', 'text', 'popup', 'popup'],
                       ['button', 'link', 'search', 'text', 'checkbox', 'radio', 'popup', 'button']]
        frames += [with_(COUNTED, ordered=o) for o in bad_ordered]
        frames += [with_(EMPTY, ordered=['button'])]
        self.assert_each(frames, False)

    def test_window_and_marks(self):
        bad_window = [[0, 25, 1280, 875.5], [0.0, 25, 1280, 875], [0, 25, 0, 875], [0, 25, 1280],
                      [True, 25, 1280, 875], ['0', 25, 1280, 875], [0, 25, 100_001, 875], [2_000_000, 0, 10, 10]]
        frames = [with_(COUNTED, window_frame=w) for w in bad_window]
        frames += [with_(MARKED, window_frame=w) for w in bad_window[:3]]
        bad_marks = [
            [], [[n, 10 + 20 * n, 100, 16, 16] for n in range(1, 14)],      # 0 and 13 rows
            [[6, 40, 120, 80, 24]], [[0, 40, 120, 80, 24]], [[13, 40, 120, 80, 24]],  # outside 1...count
            [[3, 40, 120, 80, 24], [1, 130, 120, 80, 24]], [[1, 40, 120, 80, 24], [1, 130, 120, 80, 24]],
            [[1.0, 40, 120, 80, 24]], [[True, 40, 120, 80, 24]], [[1, 40.5, 120, 80, 24]], [[1, '40', 120, 80, 24]],
            [[1, 40, 120, 80]], [[1, 40, 120, 80, 24, 0]], [[1, 40, 120, 3, 24]], [[1, 40, 120, 80, 3]],
            [[1, -1, 120, 80, 24]], [[1, 40, 24, 80, 24]], [[1, 1201, 120, 80, 24]], [[1, 40, 877, 80, 24]],
            [[1, 40, 120, 80, 24], [2, 100, 130, 80, 24]],                    # overlap
            [[1, 40, 120, 80, 24], [2, 40, 120, 80, 24]], [{'n': 1}], 'marks', [None]]
        frames += [with_(MARKED, marks=m) for m in bad_marks]
        frames += [with_(MARKED, mark_kind='checkbox'), with_(MARKED, mark_kind='image'),
                   with_(MARKED, mark_kind=['button']), with_(MARKED, mark_kind='search', marks=[[2, 40, 120, 80, 24]]),
                   with_(MARKED, ordered=['link'])]
        self.assert_each(frames, False)

    def test_bare_states_are_exact(self):
        frames = [bare('held', 'survey_counted'), bare('held', 'survey_marked'), with_(bare('held', 'x'), counts=COUNTS),
                  with_(bare('held', 'x'), window_frame=WINDOW_FRAME), with_(bare('error', 'x'), label='a'),
                  bare('confirm', 'x'), with_(bare('confirm', 'x'), token='7' * 32), bare('verified', 'x'),
                  bare('unknown', 'dispatch_unknown'), bare('dispatched', 'x'), bare('located', 'x'),
                  bare('preview', 'x')]
        self.assert_each(frames, False)

    def test_survey_vocabulary_stays_on_survey(self):
        frames = [
            {'epoch': EPOCH, 'state': 'surveyed', 'reason': 'survey_counted'},
            {'epoch': EPOCH, 'state': 'surveyed', 'kind': 'locate', 'reason': 'survey_counted'},
            {'epoch': EPOCH, 'state': 'held', 'reason': 'survey_counted'},
            {'epoch': EPOCH, 'state': 'held', 'reason': 'x', 'counts': COUNTS},
            {'epoch': EPOCH, 'state': 'located', 'kind': 'locate', 'reason': 'located_amount', 'ordered': []},
            {'epoch': EPOCH, 'state': 'preview', 'reason': 'target_preview', 'marks': MARKS},
            {'epoch': EPOCH, 'state': 'verified', 'kind': 'scroll', 'reason': 'scroll_matched', 'direction': 'down',
             'scroll_from': 420, 'scroll_to': 520, 'mark_kind': 'button'},
            {'epoch': EPOCH, 'state': 'confirm', 'kind': 'set_amount', 'reason': 'awaiting_confirmation',
             'token': '7' * 32, 'label': '식비', 'amount': 1, 'counts': COUNTS}]
        self.assert_each(frames, False)
        # Existing shapes are unchanged.
        self.assert_each([
            {'epoch': EPOCH, 'state': 'located', 'kind': 'locate', 'reason': 'located_amount', 'label': '식비',
             'number': 1, 'target_frame': [1, 2, 3, 4], 'window_frame': [0, 0, 10.5, 10]},
            {'epoch': EPOCH, 'state': 'held', 'reason': 'snapshot_incomplete'},
            {'epoch': EPOCH, 'state': 'verified', 'kind': 'scroll', 'reason': 'scroll_matched', 'direction': 'down',
             'scroll_from': 420, 'scroll_to': 520}], True)

    # -- genuine signed integers: an unsigned value never wraps ----------------

    def harness(self, mode, payload=None):
        result = subprocess.run([str(self.binary), mode], input=json.dumps(payload or []).encode(),
                                capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr.decode())   # no trap on any value
        return json.loads(result.stdout)

    def test_integer_reads_raw_json_exactly(self):
        cases = {   # raw JSON -> (full signed range, coordinate range)
            '0': (0, 0), '-0': (0, 0), '-1': (-1, -1), '1000000': (1_000_000, 1_000_000),
            '-1000000': (-1_000_000, -1_000_000), '1000001': (1_000_001, None), '-1000001': (-1_000_001, None),
            '9223372036854775807': (2**63 - 1, None), '-9223372036854775808': (-2**63, None),
            # Unsigned beyond Int64.max: refused, never wrapped to a signed value.
            '9223372036854775808': (None, None), '9223372036854775809': (None, None),
            '18446744073709550616': (None, None),     # would wrap to -1000
            '18446744073709551516': (None, None),     # would wrap to -100
            '18446744073709551615': (None, None),     # would wrap to -1
            '18446744073709551616': (None, None), '-9223372036854775809': (None, None),
            '99999999999999999999999': (None, None),
            # Doubles, exponents, booleans and other types.
            '1.0': (None, None), '0.0': (None, None), '-0.0': (None, None), '0.5': (None, None),
            '1e3': (None, None), '1E0': (None, None), '2.5e1': (None, None), '1e400': (None, None),
            'true': (None, None), 'false': (None, None), '"5"': (None, None), 'null': (None, None),
            '[5]': (None, None), '{"n": 5}': (None, None)}
        raws = [r for r in cases if r != '1e400']
        got = self.harness('integer', raws)
        for raw, (full, coord) in zip(raws, got):
            with self.subTest(raw=raw):
                self.assertEqual([cases[raw][0], cases[raw][1]], [full, coord])

    def test_integer_swift_values_never_wrap_or_trap(self):
        got = self.harness('swift')
        self.assertEqual(got, {
            'int64_max': 2**63 - 1, 'int64_min': -2**63, 'uint64_2p63': None, 'uint64_max': None,
            'uint64_small': 5, 'uint32_max': 2**32 - 1, 'int_minus_one': -1, 'swift_int': 42, 'swift_uint_max': None,
            'cf_true': None, 'cf_false': None, 'ns_true': None, 'double_one': None, 'double_half': None,
            'float_one': None, 'double_inf': None, 'double_nan': None, 'double_big': None, 'decimal_one': None,
            'decimal_2p64': None, 'string': None, 'null': None, 'absent': None})

    def test_unsigned_coordinates_never_wrap_into_a_survey(self):
        u = lambda n: 2**64 + n          # the unsigned spelling that int64Value would wrap to n
        window = [-1280, -25, 1280, 875]
        base = with_(MARKED, window_frame=window, marks=[[1, -1000, 120, 80, 24]])
        self.assert_each([base, with_(COUNTED, window_frame=window),
                          with_(COUNTED, window_frame=[-1_000_000, -1_000_000, 100_000, 100_000]),
                          with_(COUNTED, window_frame=[1_000_000, 1_000_000, 1, 1])], True)
        frames = [with_(COUNTED, window_frame=[u(-1), 25, 1280, 875]),
                  with_(COUNTED, window_frame=[0, u(-25), 1280, 875]),
                  with_(COUNTED, window_frame=[u(-1280), u(-25), 1280, 875]),
                  with_(COUNTED, window_frame=[2**63, 25, 1280, 875]),
                  with_(COUNTED, window_frame=[0, 25, 2**64 - 1, 875]),
                  with_(COUNTED, window_frame=[-1_000_001, 0, 10, 10]),
                  with_(COUNTED, window_frame=[0, 1_000_001, 10, 10]),
                  with_(COUNTED, window_frame=[-2**63, 0, 10, 10]),
                  with_(COUNTED, window_frame=[2**63 - 1, 0, 10, 10]),
                  with_(base, window_frame=[u(-1280), -25, 1280, 875]),
                  with_(base, marks=[[1, u(-1000), 120, 80, 24]]),
                  with_(base, marks=[[1, -1000, u(-20), 80, 24]]),
                  with_(base, marks=[[u(1), -1000, 120, 80, 24]]),
                  with_(base, marks=[[1, -1000, 120, 2**64 - 1, 24]]),
                  with_(base, marks=[[1, -1000, 120, 80, 24], [u(3), -800, 120, 80, 24]]),
                  with_(COUNTED, counts=dict(COUNTS, button=u(5))),
                  with_(COUNTED, counts=dict(COUNTS, link=2**63))]
        self.assert_each(frames, False)
        # Raw text exactly as an untrusted child could write it.
        text = json.dumps(with_(COUNTED, window_frame=[18446744073709551615, 25, 1280, 875]))
        self.assertIn('[18446744073709551615, 25, 1280, 875]', text)
        self.assertEqual(self.accepted([text]), [False])

    def test_unsigned_values_never_wrap_on_other_frames(self):
        u = lambda n: 2**64 + n
        scroll = {'epoch': EPOCH, 'state': 'verified', 'kind': 'scroll', 'reason': 'scroll_matched',
                  'direction': 'down', 'scroll_from': 420, 'scroll_to': 520}
        located = {'epoch': EPOCH, 'state': 'located', 'kind': 'locate', 'reason': 'located_amount',
                   'label': '식비', 'number': 1, 'row': 2, 'amount': 5, 'previous': 4}
        self.assert_each([scroll, located], True)
        self.assert_each([with_(scroll, scroll_from=u(420)), with_(scroll, scroll_to=u(520)),
                          with_(scroll, scroll_from=2**63), with_(located, number=u(1)), with_(located, row=u(2)),
                          with_(located, amount=u(5)), with_(located, previous=u(4)),
                          with_(located, amount=2**64 - 1)], False)

    def test_run_refuses_a_wrapped_unsigned_mark(self):
        window = [-1280, -25, 1280, 875]
        good = with_(MARKED, window_frame=window, marks=[[1, -1000, 120, 80, 24]])
        status, out, _ = self.run_frames([good])
        self.assertEqual((0, [good]), (status, out))
        status, out, _ = self.run_frames([with_(good, marks=[[1, 2**64 - 1000, 120, 80, 24]])])
        self.assertEqual((75, [{'epoch': EPOCH, 'state': 'error', 'reason': 'python_frame_refused'}]), (status, out))

    # -- end to end: display only, no helper, no consent ---------------------

    def run_frames(self, frames):
        with tempfile.TemporaryDirectory(prefix='haejo-live-survey-run-') as work:
            path = Path(work) / 'frames.json'
            path.write_text(json.dumps([json.dumps(f, ensure_ascii=False) for f in frames]))
            env = {'HOME': work, 'LANG': 'C', 'HARNESS_FRAMES': str(path)}
            proc = subprocess.Popen([str(self.binary), 'run', str(self.child), BUNDLE, str(PID), str(WINDOW), EPOCH],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            try:
                out, err = proc.communicate(timeout=20)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)
            return proc.returncode, [json.loads(line) for line in out.decode().splitlines()], err.decode()

    def test_run_forwards_survey_and_refuses_malformed(self):
        status, out, err = self.run_frames([MARKED])
        self.assertEqual((0, [MARKED]), (status, out))
        self.assertNotIn('button', err)
        status, out, _ = self.run_frames([with_(MARKED, label='확인')])
        self.assertEqual(75, status)
        self.assertEqual([{'epoch': EPOCH, 'state': 'error', 'reason': 'python_frame_refused'}], out)
        # A survey never stands in for a card: a confirm-shaped survey is refused.
        status, out, _ = self.run_frames([with_(bare('confirm', 'awaiting_confirmation'), token='7' * 32)])
        self.assertEqual((75, [{'epoch': EPOCH, 'state': 'error', 'reason': 'python_frame_refused'}]), (status, out))


if __name__ == '__main__':
    unittest.main()
