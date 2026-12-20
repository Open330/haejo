"""HaejoLiveCover.row: the layer read covers the whole WindowServer range.

macOS 27 lists real rows at the cursor level (CGWindowLevelForKey
kCGCursorWindowLevelKey = 2147483630); the system range is
kCGMinimumWindowLevelKey -2147483643 ... kCGMaximumWindowLevelKey 2147483631.
A valid high-layer row that does not touch the area must not block; one that
overlaps still covers; a malformed or out-of-range layer stays unreadable
(covers); extreme integers must not trap; the pinned window must still be
layer 0. Made-up rows only, built with a copy of helper/LiveDirective.swift
in a temporary folder: no window list, AX, window or event.
"""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECTIVE = ROOT / 'helper' / 'LiveDirective.swift'
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'

FIXTURE = r'''
import Foundation
import CoreGraphics

let target: UInt32 = 77, pid: Int32 = 501, other: Int32 = 700
let window = CGRect(x: 100, y: 100, width: 800, height: 600)
let field = CGRect(x: 300, y: 300, width: 160, height: 28)
let apart = CGRect(x: 1200, y: 900, width: 40, height: 40)

func rowOf(_ number: UInt32, owner: Int32, layer: Any?, _ bounds: CGRect) -> [String: Any] {
    var d: [String: Any] = [
        kCGWindowNumber as String: NSNumber(value: number),
        kCGWindowOwnerPID as String: NSNumber(value: owner),
        kCGWindowAlpha as String: NSNumber(value: 1.0),
        kCGWindowBounds as String: bounds.dictionaryRepresentation as NSDictionary,
        kCGWindowIsOnscreen as String: kCFBooleanTrue as Any,
    ]
    if let layer { d[kCGWindowLayer as String] = layer }
    return d
}
let me = rowOf(target, owner: pid, layer: NSNumber(value: 0), window)
func v(_ rows: [[String: Any]]) -> String {
    HaejoLiveCover.verdict(rows: rows, windowID: target, pid: pid, areas: [field]).rawValue
}
func over(_ layer: Any?, _ bounds: CGRect) -> String { v([rowOf(5, owner: other, layer: layer, bounds), me]) }
func pinned(_ layer: Any?) -> String { v([rowOf(target, owner: pid, layer: layer, window)]) }
func read(_ layer: Any?) -> Any {
    if let n = HaejoLiveCover.row(rowOf(5, owner: other, layer: layer, apart)).layer { return n }
    return NSNull()
}
func num(_ v: Int64) -> NSNumber { NSNumber(value: v) }

let cursor = Int64(CGWindowLevelForKey(.cursorWindow))
let maximum = Int64(CGWindowLevelForKey(.maximumWindow))
let minimum = Int64(CGWindowLevelForKey(.minimumWindow))

var levels: [String: Any] = ["cursor": cursor, "maximum": maximum, "minimum": minimum]
var c: [String: String] = [:]
var r: [String: Any] = [:]
let layers: [(String, Any?)] = [
    ("zero", num(0)), ("cursor", num(cursor)), ("maximum", num(maximum)), ("minimum", num(minimum)),
    ("old_cap_plus_one", num(1_000_000_001)), ("negative_old_cap_minus_one", num(-1_000_000_001)),
    ("above_maximum", num(maximum + 1)), ("below_minimum", num(minimum - 1)),
    ("int32_max", num(Int64(Int32.max))), ("int32_min", num(Int64(Int32.min))),
    ("int64_max", num(Int64.max)), ("int64_min", num(Int64.min)),
    ("uint64_max", NSNumber(value: UInt64.max)),
    ("float", NSNumber(value: 3.0)), ("bool", kCFBooleanTrue as Any), ("string", "3"), ("missing", nil),
]
for (name, layer) in layers {
    r[name] = read(layer)
    c["apart_" + name] = over(layer, apart)
    c["overlap_" + name] = over(layer, field)
    c["pinned_" + name] = pinned(layer)
}
let result: [String: Any] = ["levels": levels, "read": r, "verdict": c]
let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
print(String(data: data, encoding: .utf8)!)
'''

VALID = {'zero': 0, 'cursor': 2147483630, 'maximum': 2147483631, 'minimum': -2147483643,
         'old_cap_plus_one': 1_000_000_001, 'negative_old_cap_minus_one': -1_000_000_001}
INVALID = ['above_maximum', 'below_minimum', 'int32_max', 'int32_min', 'int64_max', 'int64_min',
           'uint64_max', 'float', 'bool', 'string', 'missing']


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


@unittest.skipUnless(swiftc(), 'swiftc not available')
class LiveCoverLevelsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix='haejo-live-cover-levels-') as folder:
            folder = Path(folder)
            shutil.copy(DIRECTIVE, folder / 'LiveDirective.swift')
            (folder / 'main.swift').write_text(FIXTURE)
            sdk = ['-sdk', SDK] if Path(SDK).exists() else []
            built = subprocess.run([swiftc(), '-target', TARGET, *sdk, str(folder / 'LiveDirective.swift'),
                                    str(folder / 'main.swift'), '-o', str(folder / 'run')],
                                   capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
            if built.returncode != 0:
                raise AssertionError(built.stderr[-4000:])
            ran = subprocess.run([str(folder / 'run')], capture_output=True, text=True, timeout=60,
                                 stdin=subprocess.DEVNULL)
            if ran.returncode != 0:
                raise AssertionError(f'fixture exited {ran.returncode}: {ran.stderr[-4000:]}')
            cls.result = json.loads(ran.stdout)

    def test_system_levels_are_the_observed_range(self):
        self.assertEqual(self.result['levels'],
                         {'cursor': 2147483630, 'maximum': 2147483631, 'minimum': -2147483643})

    def test_layer_read_exact(self):
        read = self.result['read']
        self.assertEqual(set(read), set(VALID) | set(INVALID))
        for name, value in VALID.items():
            self.assertEqual(read[name], value, name)
        for name in INVALID:
            self.assertIsNone(read[name], name)

    def test_valid_disjoint_row_does_not_block(self):
        verdict = self.result['verdict']
        for name in VALID:
            self.assertEqual(verdict['apart_' + name], 'clear', name)

    def test_any_overlapping_row_covers(self):
        verdict = self.result['verdict']
        for name in list(VALID) + INVALID:
            self.assertEqual(verdict['overlap_' + name], 'covered', name)

    def test_malformed_or_out_of_range_disjoint_row_covers(self):
        verdict = self.result['verdict']
        for name in INVALID:
            self.assertEqual(verdict['apart_' + name], 'covered', name)

    def test_pinned_window_must_be_layer_zero(self):
        verdict = self.result['verdict']
        self.assertEqual(verdict['pinned_zero'], 'clear')
        for name in [n for n in VALID if n != 'zero'] + INVALID:
            self.assertEqual(verdict['pinned_' + name], 'unknown', name)

    def test_case_set_is_complete(self):
        names = list(VALID) + INVALID
        expected = {f'{kind}_{name}' for kind in ('apart', 'overlap', 'pinned') for name in names}
        self.assertEqual(set(self.result['verdict']), expected)

    def test_layer_guard_source(self):
        source = DIRECTIVE.read_text()
        body = re.search(r'static func row\(_ raw: \[String: Any\]\) -> Row \{(.*?)\n    \}\n', source, re.S)
        self.assertIsNotNone(body)
        body = body.group(1)
        layer = [line for line in body.splitlines() if 'keys[2]' in line]
        self.assertEqual(len(layer), 1)
        self.assertIn('CGWindowLevelForKey(.minimumWindow)', layer[0])
        self.assertIn('CGWindowLevelForKey(.maximumWindow)', layer[0])
        self.assertNotIn('abs(', body)


if __name__ == '__main__':
    unittest.main()
