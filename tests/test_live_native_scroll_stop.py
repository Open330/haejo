"""Stop and a gone caller end a window-scoped native scroll with no late write.

windowScopeNativeScrollWrite re-proves the bar (many AX reads) and reads its
value before the one AXUIElementSetAttributeValue. A stop press or a closed
client during any of those reads must refuse with `aborted_by_user` /
`client_disconnected` and send nothing; the role scan in
windowScopeNativeScrollBar must stop reading roles once either happens.

Synthetic only: the two real functions are compiled alone with stubbed AX
reads and a recording setter. AXUIElementCreateApplication only makes a
reference for a made-up pid; nothing is sent to any process, no permission,
window or event is touched.
"""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'helper' / 'ParallelWindows.swift'
FINAL_GUARD = 'if let stop=windowScopeScrollStop() { return parallelRefusal(stop) }'


def _section(text, begin, end):
    return text[text.index(begin):text.index(end) + len(end)]


def _function(text, signature):
    part = text[text.index(signature):]
    return part[:part.index('\n}\n') + 3]


STUBS = r'''
import Foundation
import ApplicationServices

struct ParallelWindowScope { let pid: pid_t; let id: CGWindowID; let start: Double; let window: AXUIElement }
func parallelRefusal(_ code: String) -> [String:Any] {
    ["type":"error","error":code,"effect":"not_started","retryable":code.hasSuffix("busy")]
}
final class AbortState { var stopped = false; var isStopped: Bool { stopped } }
let abortState = AbortState()
enum NativeApproval { static var callerGone: () -> Bool = { false } }

let scopePid: pid_t = 4242
// Made-up pids: references only, never messaged (every AX call is stubbed).
let element = AXUIElementCreateApplication(90001)
let area = AXUIElementCreateApplication(90002)
let window = AXUIElementCreateApplication(90003)
let bar = AXUIElementCreateApplication(90004)
let other = AXUIElementCreateApplication(90005)
var gone = false
var reads = 0, roleReadsAfterFlip = 0, writes = 0
var flipAt = -1, flipKind = ""
var flipped = false
func flip() {
    flipped = true
    if flipKind == "stop" { abortState.stopped = true; gone = true } else { gone = true }
}
func attr(_ el: AXUIElement, _ name: String) -> CFTypeRef? {
    if flipped && name == kAXRoleAttribute as String { roleReadsAfterFlip += 1 }
    reads += 1
    defer { if reads == flipAt { flip() } }
    func role(_ n: AXUIElement) -> String {
        CFEqual(n, element) ? "AXStaticText" : CFEqual(n, area) ? "AXScrollArea" :
        CFEqual(n, bar) ? "AXScrollBar" : CFEqual(n, window) ? "AXWindow" : "AXGroup"
    }
    switch name {
    case kAXRoleAttribute as String: return role(el) as CFString
    case kAXParentAttribute as String:
        return CFEqual(el, element) || CFEqual(el, bar) ? area : CFEqual(el, area) ? window : nil
    case kAXWindowAttribute as String: return window
    case kAXOrientationAttribute as String: return "AXVerticalOrientation" as CFString
    case kAXEnabledAttribute as String: return kCFBooleanTrue
    case kAXValueAttribute as String: return NSNumber(value: 0.5)
    default: return nil
    }
}
func documentValidateElement(_ element: AXUIElement, window: AXUIElement) throws {}
func comboBoxChildren(_ node: AXUIElement, _ limit: Int) -> [AXUIElement]? { CFEqual(node, area) ? [bar] : nil }
func nativeProcessStartIdentity(_ pid: pid_t) -> Double? { 1.0 }
struct WindowListingDiagnostic { var status = "ok" }
func realWindows(of app: AXUIElement, diagnostic: inout WindowListingDiagnostic) -> [AXUIElement] { [window] }
func nativeWindowID(_ el: AXUIElement) -> CGWindowID? { 7 }
func AXUIElementGetPid(_ el: AXUIElement, _ pid: UnsafeMutablePointer<pid_t>) -> AXError { pid.pointee = scopePid; return .success }
func AXUIElementIsAttributeSettable(_ el: AXUIElement, _ a: CFString, _ s: UnsafeMutablePointer<DarwinBoolean>) -> AXError {
    s.pointee = true; return .success
}
func AXUIElementSetAttributeValue(_ el: AXUIElement, _ a: CFString, _ v: CFTypeRef) -> AXError { writes += 1; return .success }
'''

PROBE = r'''
let scope = ParallelWindowScope(pid: scopePid, id: 7, start: 1.0, window: window)
let action: [String: Any] = ["name": "scroll", "element_index": 3, "direction": "down"]
func reset(_ at: Int, _ kind: String) {
    reads = 0; roleReadsAfterFlip = 0; writes = 0; flipAt = at; flipKind = kind; flipped = false
    abortState.stopped = false; gone = false
}
NativeApproval.callerGone = { gone }
var out: [String: Any] = [:]
reset(-1, "")
let base = windowScopeNativeScrollWrite("o1", element, action, scope, bar: bar)
out["base_type"] = base["type"] as? String ?? ""
out["base_writes"] = writes
let total = reads
out["total_reads"] = total
var cases: [[String: Any]] = []
for kind in ["stop", "gone"] {
    for at in 1...total {
        reset(at, kind)
        let reply = windowScopeNativeScrollWrite("o1", element, action, scope, bar: bar)
        cases.append(["kind": kind, "at": at, "writes": writes, "error": reply["error"] as? String ?? "",
                      "effect": reply["effect"] as? String ?? "", "role_after": roleReadsAfterFlip])
    }
}
out["cases"] = cases
// act()'s recheck: a stop during the bar proof is a stop, not a scope limit.
var proved: AXUIElement?
reset(-1, "")
out["recheck_base"] = windowScopeNativeScrollRecheck(element, action, scope, proved: &proved) ?? ""
var rechecks: [[String: Any]] = []
for kind in ["stop", "gone"] {
    for at in 1...reads {
        reset(at, kind)
        let code = windowScopeNativeScrollRecheck(element, action, scope, proved: &proved)
        rechecks.append(["kind": kind, "at": at, "error": code ?? "", "proved": proved != nil])
    }
}
out["rechecks"] = rechecks
// The bar lookup alone: stop mid-scan reads no further roles and proves nothing.
reset(1, "stop")
out["bar_after_stop"] = windowScopeNativeScrollBar(element, window: window, pid: scopePid) == nil
out["bar_role_after"] = roleReadsAfterFlip
reset(-1, ""); abortState.stopped = true
out["bar_stopped_reads"] = windowScopeNativeScrollBar(element, window: window, pid: scopePid) == nil ? reads : -1
let data = try! JSONSerialization.data(withJSONObject: out)
print(String(data: data, encoding: .utf8)!)
'''


@unittest.skipUnless(shutil.which('swiftc'), 'swiftc is required')
class NativeScrollStopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SOURCE.read_text()
        cls.section = _section(cls.text, '// BEGIN WindowScopedNativeScroll', '// END WindowScopedNativeScroll')
        cls.bar_fn = _function(cls.text, 'func windowScopeNativeScrollBar(')
        cls.stop_fn = _function(cls.text, 'func windowScopeScrollStop(')
        cls.recheck_fn = _function(cls.text, 'func windowScopeNativeScrollRecheck(')
        cls.write_fn = _function(cls.text, 'func windowScopeNativeScrollWrite(')

    def run_probe(self, write_fn):
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / 'main.swift'
            main.write_text(STUBS + self.section + '\n' + self.stop_fn + '\n' + self.recheck_fn + '\n' + self.bar_fn + '\n' + write_fn + '\n' + PROBE)
            binary = Path(tmp) / 'probe'
            built = subprocess.run(['swiftc', '-O', str(main), '-o', str(binary)],
                                   capture_output=True, text=True, timeout=300)
            self.assertEqual(built.returncode, 0, built.stderr[-4000:])
            ran = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
            self.assertEqual(ran.returncode, 0, ran.stderr[-2000:])
            return json.loads(ran.stdout)

    def test_stop_or_gone_after_any_read_never_writes(self):
        out = self.run_probe(self.write_fn)
        self.assertEqual(out['base_type'], 'acted')
        self.assertEqual(out['base_writes'], 1)
        self.assertGreater(out['total_reads'], 5)
        self.assertEqual(len(out['cases']), 2 * out['total_reads'])
        for case in out['cases']:
            want = 'aborted_by_user' if case['kind'] == 'stop' else 'client_disconnected'
            self.assertEqual(case['writes'], 0, case)
            self.assertEqual(case['error'], want, case)
            self.assertEqual(case['effect'], 'not_started', case)
            # Once stopped or disconnected, the scan reads no more roles.
            self.assertEqual(case['role_after'], 0, case)

    def test_stop_during_the_recheck_is_not_a_scope_limit(self):
        out = self.run_probe(self.write_fn)
        self.assertEqual('', out['recheck_base'])
        self.assertTrue(out['rechecks'])
        for case in out['rechecks']:
            want = 'aborted_by_user' if case['kind'] == 'stop' else 'client_disconnected'
            # A flip on the last read still proves the bar; the write step then refuses.
            self.assertIn(case['error'], (want, ''), case)
            self.assertEqual(case['proved'], case['error'] == '', case)
        self.assertTrue(any(case['error'] for case in out['rechecks']))

    def test_role_scan_is_bounded_by_stop(self):
        out = self.run_probe(self.write_fn)
        self.assertTrue(out['bar_after_stop'])
        self.assertEqual(out['bar_role_after'], 0)
        # Already stopped: the walk ends before the first AX read.
        self.assertEqual(out['bar_stopped_reads'], 0)

    def test_final_guard_is_what_stops_a_stop_after_the_last_read(self):
        # Without the last guard, a stop during the final value read writes.
        self.assertEqual(self.write_fn.count(FINAL_GUARD), 1)
        out = self.run_probe(self.write_fn.replace(FINAL_GUARD, ''))
        last = [c for c in out['cases'] if c['at'] == out['total_reads']]
        self.assertTrue(last and all(c['writes'] == 1 for c in last), last)

    def test_final_guard_sits_after_every_read_right_before_the_setter(self):
        fn = self.write_fn
        guard = fn.index(FINAL_GUARD)
        setter = fn.index('AXUIElementSetAttributeValue(bar,')
        self.assertLess(guard, setter)
        between = fn[guard:setter]
        for read in ('attr(', 'windowScopeNativeScrollBar(', 'documentValidateElement(', 'nativeProcessStartIdentity('):
            self.assertNotIn(read, between)
            self.assertLess(fn.rindex(read), guard)
        self.assertEqual(fn.count('AXUIElementSetAttributeValue('), 1)
        stop = self.stop_fn
        # Stop wins over a gone caller (callerGone includes stop).
        self.assertLess(stop.index('abortState.isStopped'), stop.index('NativeApproval.callerGone()'))
        self.assertLess(stop.index('"aborted_by_user"'), stop.index('"client_disconnected"'))

    def test_role_guard_precedes_the_role_read(self):
        role = self.bar_fn[self.bar_fn.index('func role(_ node:AXUIElement)'):]
        role = role[:role.index('\n    }\n')]
        guard = role.index('guard !abortState.isStopped,!NativeApproval.callerGone() else { return nil }')
        self.assertLess(guard, role.index('attr(node,kAXRoleAttribute'))


if __name__ == '__main__':
    unittest.main()
