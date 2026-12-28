"""A window-scoped (`--window-id`) accessibility scroll of a native NSScrollView.

Round 8 on a real Mac: after three scoped 저장 presses worked in the isolated
native fixture, a scoped scroll of its own `qa-scroll` view was refused with
`window_scope_requires_app` because the scope allowed page scrolls only. The
helper now allows exactly one native shape: the single vertical, enabled,
writable scroll bar that is a direct child of the scroll area enclosing the
observed element, in the pinned window, owned by the pinned process; proved in
the preflight and again in act() before the scroll branch. Everything else
keeps the old refusal.

Synthetic only: the decision section is compiled alone with integer nodes, and
the wiring is checked on the source. No app, window, permission or event.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper'


def _section(text, begin, end):
    return text[text.index(begin):text.index(end) + len(end)]


def _function(text, signature):
    part = text[text.index(signature):]
    return part[:part.index('\n}\n') + 3]


PROBE = r'''
let same: (Int, Int) -> Bool = { $0 == $1 }
var out: [String: Bool] = [:]

// Parameters.
let params: [String: [String: Any]] = [
    "minimal": ["name": "scroll", "element_index": 3],
    "down": ["name": "scroll", "element_index": 3, "direction": "down"],
    "up_pages": ["name": "scroll", "element_index": 3, "direction": "up", "pages": 10],
    "pages_1": ["name": "scroll", "element_index": 3, "pages": 1],
    "x_left": ["name": "scroll", "element_index": 3, "direction": "left"],
    "x_right": ["name": "scroll", "element_index": 3, "direction": "right"],
    "x_dir_bool": ["name": "scroll", "element_index": 3, "direction": true],
    "x_dir_null": ["name": "scroll", "element_index": 3, "direction": NSNull()],
    "x_point": ["name": "scroll", "element_index": 3, "point": ["x": 1, "y": 1]],
    "x_route": ["name": "scroll", "element_index": 3, "route": "pointer"],
    "x_title": ["name": "scroll", "element_index": 3, "title": "qa-scroll"],
    "x_window_index": ["name": "scroll", "element_index": 3, "window_index": 0],
    "x_pages_0": ["name": "scroll", "element_index": 3, "pages": 0],
    "x_pages_11": ["name": "scroll", "element_index": 3, "pages": 11],
    "x_pages_float": ["name": "scroll", "element_index": 3, "pages": 1.5],
    "x_pages_bool": ["name": "scroll", "element_index": 3, "pages": true],
    "x_pages_text": ["name": "scroll", "element_index": 3, "pages": "1"],
    "x_no_index": ["name": "scroll", "direction": "down"],
    "x_name": ["name": "click", "element_index": 3],
]
for (key, action) in params { out["param_" + key] = WindowScopedNativeScroll.parametersAllowed(action) }

// Ancestor walk: node -> (role, owned, parent).
typealias Tree = [Int: ScopedScrollNodeRead<Int>]
func walk(_ tree: Tree, from start: Int = 0) -> Int? {
    WindowScopedNativeScroll.area(from: start, read: { tree[$0] }, same: same)
}
let good: Tree = [0: .init(role: "AXStaticText", owned: true, parent: 1),
                  1: .init(role: "AXGroup", owned: true, parent: 2),
                  2: .init(role: "AXScrollArea", owned: true, parent: 9),
                  9: .init(role: "AXWindow", owned: true, parent: nil)]
out["area_descendant"] = walk(good) == 2
out["area_itself"] = walk(good, from: 2) == 2
var t = good; t[1] = .init(role: "AXGroup", owned: false, parent: 2); out["area_x_foreign_step"] = walk(t) != nil
t = good; t[2] = .init(role: "AXScrollArea", owned: false, parent: 9); out["area_x_foreign_area"] = walk(t) != nil
t = good; t[1] = .init(role: "AXGroup", owned: true, parent: 0); out["area_x_cycle"] = walk(t) != nil
t = good; t[1] = .init(role: "AXWindow", owned: true, parent: 2); out["area_x_window_first"] = walk(t) != nil
t = good; t[1] = .init(role: "AXWebArea", owned: true, parent: 2); out["area_x_web"] = walk(t) != nil
t = good; t[1] = .init(role: "AXSheet", owned: true, parent: 2); out["area_x_sheet"] = walk(t) != nil
t = good; t[1] = .init(role: "AXPopover", owned: true, parent: 2); out["area_x_popover"] = walk(t) != nil
t = good; t[1] = nil; out["area_x_unreadable"] = walk(t) != nil
t = good; t[1] = .init(role: "", owned: true, parent: 2); out["area_x_empty_role"] = walk(t) != nil
t = good; t[1] = .init(role: "AXGroup", owned: true, parent: nil); out["area_x_orphan"] = walk(t) != nil
var deep: Tree = [:]
for i in 0..<12 { deep[i] = .init(role: "AXGroup", owned: true, parent: i + 1) }
deep[12] = .init(role: "AXScrollArea", owned: true, parent: nil)
out["area_x_too_deep"] = walk(deep) != nil
deep[0] = nil; deep[1] = nil
out["area_eleven_steps"] = walk(deep, from: 2) == 12

// Bars of the area.
func bar(_ node: Int, _ orientation: String? = "AXVerticalOrientation", owned: Bool = true, parent: Bool = true,
         enabled: Bool? = true, settable: Bool = true, value: Double? = 0.25) -> ScopedScrollBarRead<Int> {
    .init(node: node, owned: owned, parentIsArea: parent, orientation: orientation, enabled: enabled,
          settable: settable, value: value)
}
let horizontal = bar(21, "AXHorizontalOrientation", enabled: false, settable: false, value: nil)
out["bar_vertical"] = WindowScopedNativeScroll.bar([bar(20)]) == 20
out["bar_vertical_with_horizontal"] = WindowScopedNativeScroll.bar([horizontal, bar(20)]) == 20
out["bar_edges"] = WindowScopedNativeScroll.bar([bar(20, value: 0)]) == 20 && WindowScopedNativeScroll.bar([bar(20, value: 1)]) == 20
out["bar_x_none"] = WindowScopedNativeScroll.bar([]) != nil
out["bar_x_horizontal_only"] = WindowScopedNativeScroll.bar([bar(21, "AXHorizontalOrientation")]) != nil
out["bar_x_two_vertical"] = WindowScopedNativeScroll.bar([bar(20), bar(22)]) != nil
out["bar_x_disabled"] = WindowScopedNativeScroll.bar([bar(20, enabled: false)]) != nil
out["bar_x_enabled_unknown"] = WindowScopedNativeScroll.bar([bar(20, enabled: nil)]) != nil
out["bar_x_read_only"] = WindowScopedNativeScroll.bar([bar(20, settable: false)]) != nil
out["bar_x_no_value"] = WindowScopedNativeScroll.bar([bar(20, value: nil)]) != nil
out["bar_x_nan"] = WindowScopedNativeScroll.bar([bar(20, value: .nan)]) != nil
out["bar_x_above"] = WindowScopedNativeScroll.bar([bar(20, value: 1.5)]) != nil
out["bar_x_below"] = WindowScopedNativeScroll.bar([bar(20, value: -0.1)]) != nil
out["bar_x_foreign"] = WindowScopedNativeScroll.bar([bar(20, owned: false)]) != nil
out["bar_x_other_parent"] = WindowScopedNativeScroll.bar([bar(20, parent: false)]) != nil
out["bar_x_sibling_foreign"] = WindowScopedNativeScroll.bar([bar(20), bar(21, "AXHorizontalOrientation", owned: false)]) != nil
out["bar_x_sibling_unknown_orientation"] = WindowScopedNativeScroll.bar([bar(20), bar(21, nil)]) != nil
out["bar_x_too_many"] = WindowScopedNativeScroll.bar([bar(20)] + (0..<40).map { bar(100 + $0, "AXHorizontalOrientation") }) != nil
out["bar_forty"] = WindowScopedNativeScroll.bar([bar(20)] + (0..<39).map { bar(100 + $0, "AXHorizontalOrientation") }) == 20
out["limits"] = WindowScopedNativeScroll.maxChildren == 160 && WindowScopedNativeScroll.maxScrollBars == 40

// Child scan of the area: node -> role, bar node -> its read. The real-Mac
// NSScrollView shape: 40 AXStaticText rows plus one direct vertical bar.
func childRole(_ node: Int) -> String? {
    if node >= 5000 { return "AXScrollBar" }
    if node >= 1000 { return "AXStaticText" }
    return nil
}
func scan(_ kids: [Int], reads: [Int: ScopedScrollBarRead<Int>] = [:]) -> Int? {
    WindowScopedNativeScroll.scan(kids, role: childRole,
                                  read: { reads[$0] ?? bar($0, "AXHorizontalOrientation") })
}
func rows(_ n: Int) -> [Int] { (0..<n).map { 1000 + $0 } }
let vbar = [5000: bar(5000)]
out["scan_qa_41"] = scan(rows(40) + [5000], reads: vbar) == 5000
out["scan_bar_first_41"] = scan([5000] + rows(40), reads: vbar) == 5000
out["scan_80"] = scan(rows(79) + [5000], reads: vbar) == 5000
out["scan_160"] = scan(rows(159) + [5000], reads: vbar) == 5000
out["scan_160_with_horizontal"] = scan(rows(158) + [5001, 5000], reads: vbar) == 5000
out["scan_x_161"] = scan(rows(160) + [5000], reads: vbar) != nil
out["scan_x_200"] = scan(rows(199) + [5000], reads: vbar) != nil
out["scan_x_no_bar_41"] = scan(rows(41)) != nil
out["scan_x_unreadable_role"] = scan(rows(20) + [7] + rows(19).map { $0 + 100 } + [5000], reads: vbar) != nil
out["scan_x_foreign_bar"] = scan(rows(40) + [5000], reads: [5000: bar(5000, owned: false)]) != nil
out["scan_x_other_parent"] = scan(rows(40) + [5000], reads: [5000: bar(5000, parent: false)]) != nil
out["scan_x_disabled"] = scan(rows(40) + [5000], reads: [5000: bar(5000, enabled: false)]) != nil
out["scan_x_read_only"] = scan(rows(40) + [5000], reads: [5000: bar(5000, settable: false)]) != nil
out["scan_x_value_out"] = scan(rows(40) + [5000], reads: [5000: bar(5000, value: 2)]) != nil
out["scan_x_two_vertical"] = scan(rows(40) + [5000, 5002], reads: [5000: bar(5000), 5002: bar(5002)]) != nil
out["scan_x_sibling_foreign"] = scan(rows(40) + [5000, 5001],
                                     reads: [5000: bar(5000), 5001: bar(5001, "AXHorizontalOrientation", owned: false)]) != nil
out["scan_x_41_bars_in_160"] = scan(rows(100) + [5000] + (0..<40).map { 5100 + $0 }, reads: vbar) != nil
out["scan_40_bars_in_160"] = scan(rows(100) + [5000] + (0..<39).map { 5100 + $0 }, reads: vbar) == 5000

// The final write: only the proved bar, proved again and unchanged.
out["same_bar"] = WindowScopedNativeScroll.sameBar(proved: 20, again: 20, same: same)
out["same_bar_x_changed"] = WindowScopedNativeScroll.sameBar(proved: 20, again: 22, same: same)
out["same_bar_x_gone"] = WindowScopedNativeScroll.sameBar(proved: 20, again: nil, same: same)
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
'''


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swift'), 'Swift macOS required')
class DecisionSectionTests(unittest.TestCase):
    def test_only_the_narrow_vertical_shape_passes(self):
        source = (HELPER / 'ParallelWindows.swift').read_text()
        section = _section(source, '// BEGIN WindowScopedNativeScroll', '// END WindowScopedNativeScroll')
        for banned in ('AXUIElement', 'CGEvent', 'NSWorkspace', 'print(', 'NSLog'):
            self.assertNotIn(banned, section, banned)
        with tempfile.TemporaryDirectory(prefix='haejo-native-scroll-') as folder:
            path = Path(folder) / 'main.swift'
            path.write_text('import Foundation\n' + section + PROBE)
            result = subprocess.run(['swift', str(path)], capture_output=True, text=True, timeout=120)
        self.assertEqual(0, result.returncode, result.stderr)
        values = json.loads(result.stdout)
        allowed = {k: v for k, v in values.items() if '_x_' not in k and not k.startswith('param_x_')}
        denied = {k: v for k, v in values.items() if k not in allowed}
        self.assertTrue(allowed and all(allowed.values()), allowed)
        self.assertTrue(denied and not any(denied.values()), {k: v for k, v in denied.items() if v})
        self.assertGreaterEqual(len(denied), 40)


class WiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parallel = (HELPER / 'ParallelWindows.swift').read_text()
        cls.helper = (HELPER / 'HaejoHelper.swift').read_text()
        cls.problem = _function(cls.parallel, 'func windowScopeActionProblem(')
        cls.glue = _function(cls.parallel, 'func windowScopeNativeScrollBar(')
        cls.recheck = _function(cls.parallel, 'func windowScopeNativeScrollRecheck(')

    def test_preflight_allows_page_scroll_and_only_the_proved_native_bar(self):
        self.assertNotIn('if name=="scroll" { return web ? nil : "window_scope_requires_app" }', self.problem)
        branch = self.problem[self.problem.index('    if name=="scroll" {'):self.problem.index('    if name=="select_option"')]
        self.assertIn('if web { return nil }', branch)
        self.assertIn('guard WindowScopedNativeScroll.parametersAllowed(action) else { return "window_scope_requires_app" }\n'
                      '        guard windowScopeNativeScrollBar(element,window:window,pid:scope.pid) != nil else {\n'
                      '            return windowScopeScrollStop() ?? "window_scope_requires_app"', branch)
        # After identity, the window listing, the sheet/modal refusal and the element's own window check.
        order = ['nativeProcessStartIdentity(scope.pid)==scope.start', 'realWindows(of:',
                 'nativeWindowID($0)==scope.id && CFEqual($0,scope.window)', 'kAXModalAttribute',
                 'try documentValidateElement(element,window:window)', '    if name=="scroll" {']
        positions = [self.problem.index(marker) for marker in order]
        self.assertEqual(sorted(positions), positions)
        # The shared guard still refuses a point and a malformed index first.
        self.assertIn('action["point"] == nil', self.problem)
        self.assertIn('CFGetTypeID(raw) != CFBooleanGetTypeID()', self.problem)

    def test_glue_reads_only_inside_the_pinned_window(self):
        for needed in ('WindowScopedNativeScroll.area(from:element', 'AXUIElementGetPid(node,&owner) == .success && owner==pid',
                       'node(attr(area,kAXWindowAttribute as String)),CFEqual(areaWindow,window)',
                       '(try? documentValidateElement(area,window:window)) != nil',
                       'comboBoxChildren(area,WindowScopedNativeScroll.maxChildren)',
                       'WindowScopedNativeScroll.scan(kids,role:{ role($0) },read:{ kid in', 'guard let bar=found,',
                       'CFEqual($0,area)', 'kAXEnabledAttribute', 'kAXOrientationAttribute',
                       'AXUIElementIsAttributeSettable(kid,kAXValueAttribute as CFString,&settable)',
                       '(try? documentValidateElement(bar,window:window)) != nil',
                       'if role(element)=="AXScrollBar" && !CFEqual(element,bar) { return nil }'):
            self.assertIn(needed, self.glue, needed)
        for banned in ('AXUIElementSetAttributeValue', 'AXUIElementPerformAction', 'CGEvent', '.post(',
                       'elementAtPoint(', 'AXUIElementCopyElementAtPosition', 'scrollWheel', 'realWindows(',
                       'kAXTitleAttribute', 'kAXFocused', 'NSWorkspace', 'activate('):
            self.assertNotIn(banned, self.glue, banned)

    def test_recheck_repeats_identity_window_modal_and_bar(self):
        order = ['WindowScopedNativeScroll.parametersAllowed(action)', 'nativeProcessStartIdentity(scope.pid)==scope.start',
                 'realWindows(of:AXUIElementCreateApplication(scope.pid),diagnostic:&diagnostic)',
                 'diagnostic.status=="ok",matches.count==1,CFEqual(matches[0],scope.window)',
                 'kAXModalAttribute', '"AXSheets"', 'documentValidateElement(element,window:scope.window)',
                 'guard let bar=windowScopeNativeScrollBar(element,window:scope.window,pid:scope.pid) '
                 'else {\n        return windowScopeScrollStop() ?? "window_scope_requires_app"',
                 'proved=bar\n    return nil']
        positions = [self.recheck.index(marker) for marker in order]
        self.assertEqual(sorted(positions), positions)
        # Cleared first, so no refusal leaves an earlier bar behind.
        self.assertLess(self.recheck.index('    proved=nil\n'), positions[0])
        self.assertEqual(1, self.recheck.count('proved=bar'))
        for banned in ('AXUIElementSetAttributeValue', 'AXUIElementPerformAction', 'CGEvent', 'scrollBar(near:'):
            self.assertNotIn(banned, self.recheck, banned)

    def test_write_is_the_proved_bar_rechecked_at_the_write(self):
        write = _function(self.parallel, 'func windowScopeNativeScrollWrite(')
        order = ['WindowScopedNativeScroll.parametersAllowed(action)', 'direction=="up" || direction=="down"',
                 'abortState.isStopped', 'nativeProcessStartIdentity(scope.pid)==scope.start',
                 '(try? documentValidateElement(element,window:scope.window)) != nil',
                 'WindowScopedNativeScroll.sameBar(proved:bar,\n',
                 'again:windowScopeNativeScrollBar(element,window:scope.window,pid:scope.pid),',
                 'same:{ CFEqual($0,$1) }) else { return parallelRefusal(windowScopeScrollStop() ?? "window_scope_changed") }',
                 'attr(bar,kAXValueAttribute as String)', 'current.isFinite,current>=0,current<=1',
                 'let wanted=min(1.0,max(0.0,current+step))',
                 'if let stop=windowScopeScrollStop() { return parallelRefusal(stop) }',
                 'AXUIElementSetAttributeValue(bar,kAXValueAttribute as CFString,wanted as CFTypeRef)',
                 '"effect":"unknown"', '["type":"acted","action":"scroll","obs_id":obsID']
        positions = [write.index(marker) for marker in order]
        self.assertEqual(sorted(positions), positions)
        # Stop or a gone caller reports the stop code over "window_scope_changed".
        self.assertIn('abortState.isStopped ? "aborted_by_user" : NativeApproval.callerGone() ? "client_disconnected" : nil',
                      _function(self.parallel, 'func windowScopeScrollStop('))
        # The last windowScopeScrollStop() guard sits after every AX read and directly
        # before the sole setter: nothing reads AX between it and the write.
        setter = write.index('AXUIElementSetAttributeValue(')
        last_guard = write.rindex('if let stop=windowScopeScrollStop() { return parallelRefusal(stop) }', 0, setter)
        self.assertEqual(last_guard, write.rindex('windowScopeScrollStop()', 0, setter) - len('if let stop='))
        for read in ('attr(', 'AXUIElementCopy', 'windowScopeNativeScrollBar(', 'documentValidateElement(',
                     'nativeProcessStartIdentity(', 'AXUIElementGetPid(', 'AXUIElementIsAttributeSettable('):
            if read in write[:setter]:
                self.assertLess(write[:setter].rindex(read), last_guard, read)
        self.assertNotIn('return', write[last_guard + len('if let stop=windowScopeScrollStop() { return parallelRefusal(stop) }'):setter])
        self.assertEqual(1, write.count('if let stop=windowScopeScrollStop() { return parallelRefusal(stop) }'))
        # One write, of the parameter `bar`; no other bar search or lookup feeds it.
        self.assertEqual(1, write.count('AXUIElementSetAttributeValue('))
        self.assertEqual(1, write.count('windowScopeNativeScrollBar('))
        for banned in ('scrollBar(near:', 'comboBoxChildren(', 'kAXChildrenAttribute', 'kAXParentAttribute',
                       'WindowScopedNativeScroll.area(', 'WindowScopedNativeScroll.scan(', 'AXUIElementPerformAction',
                       'CGEvent', '.post(', 'elementAtPoint(', 'AXUIElementCopyElementAtPosition', 'scrollWheel',
                       'kAXTitleAttribute', 'kAXFocused', 'NSWorkspace', 'activate(', '"left"', '"right"',
                       'action["point"]'):
            self.assertNotIn(banned, write, banned)
        self.assertIn('let direction=(action["direction"] ?? "down") as? String,direction=="up" || direction=="down",',
                      write)
        self.assertIn('let step=0.1*pages.doubleValue*(direction=="up" ? -1:1)', write)
        # Every refusal before the write sends nothing.
        before = write[:write.index('AXUIElementSetAttributeValue(')]
        self.assertNotIn('"effect":"unknown"', before)
        # The native-scroll region of ParallelWindows.swift writes only there.
        region = self.parallel[self.parallel.index('// MARK: - Window-scoped native scroll'):
                               self.parallel.index('final class ParallelSession {')]
        self.assertEqual(1, region.count('AXUIElementSetAttributeValue('))

    def test_child_bound_matches_live_scroll_and_legacy_search_is_unchanged(self):
        section = _section(self.parallel, '// BEGIN WindowScopedNativeScroll', '// END WindowScopedNativeScroll')
        live = (HELPER / 'LiveDirective.swift').read_text()
        self.assertIn('    static let maxChildren = 160\n', live)
        self.assertIn('    static let maxChildren = 160\n', section)
        self.assertIn('    static let maxScrollBars = 40\n', section)
        self.assertIn('guard reads.count <= maxScrollBars,', section)
        self.assertIn('guard kids.count <= maxChildren else { return nil }', section)
        self.assertIn('guard let kidRole = role(kid) else { return nil }', section)
        # Unscoped and page scrolls keep the legacy resolver and its own bound.
        legacy = _function(self.helper, '@Sendable func scrollBar(near element: AXUIElement')
        self.assertIn('guard let kids=comboBoxChildren(here,40) else {return nil}', legacy)
        self.assertIn('return matches.count==1 ? matches[0]:nil', legacy)

    def test_act_rechecks_before_the_unchanged_scroll_branch(self):
        body = self.helper[self.helper.index('func act(_ obsID: String'):]
        hook = body.index('    if name == "scroll", let scope = ParallelWindowState.shared.current, let scoped = element(),')
        for earlier in ('NativeApproval.gate(', 'if let liveDispatch', 'if let origin=credentialOrigin'):
            self.assertLess(body.index(earlier), hook, earlier)
        self.assertLess(hook, body.index('    switch name {\n    case "window_input":'))
        segment = body[hook:body.index('    switch name {\n    case "window_input":')]
        self.assertIn('webAreaAncestor(scoped) == nil', segment)
        self.assertIn('guard scope.pid == p else { return parallelRefusal("window_scope_changed") }', segment)
        order = ['guard scope.pid == p else { return parallelRefusal("window_scope_changed") }',
                 'var provedBar: AXUIElement? = nil',
                 'if let problem = windowScopeNativeScrollRecheck(scoped, action, scope, proved: &provedBar) '
                 '{ return parallelRefusal(problem) }',
                 'guard let provedBar else { return parallelRefusal("window_scope_requires_app") }',
                 'return windowScopeNativeScrollWrite(obsID, scoped, action, scope, bar: provedBar)']
        positions = [segment.index(marker) for marker in order]
        self.assertEqual(sorted(positions), positions)
        self.assertEqual(1, self.helper.count('windowScopeNativeScrollRecheck('))
        self.assertEqual(1, self.helper.count('windowScopeNativeScrollWrite('))
        # The scoped native path returns before the legacy branch: no second bar search.
        for banned in ('scrollBar(near:', 'AXUIElementSetAttributeValue('):
            self.assertNotIn(banned, segment, banned)
        # The scroll branch keeps its own resolver, guards and single write.
        branch = body[body.index('    case "scroll":'):body.index('    case "secondary_action":')]
        self.assertIn('scrollBar(near: el, vertical: wantVertical,expectedPID:p)', branch)
        self.assertEqual(1, branch.count('AXUIElementSetAttributeValue('))
        self.assertIn('"effect": "unknown"', branch)
        self.assertNotIn('ParallelWindowState', branch)

    def test_other_scope_refusals_are_unchanged(self):
        for kept in ('return web && role=="AXPopUpButton" ? nil : "window_scope_requires_app"',
                     'if name=="click" && action["route"] != nil { return web ? nil : "window_scope_requires_app" }',
                     'return "window_scope_requires_app"\n        }\n        var names: CFArray?',
                     'func windowScopePointerRefusal()'):
            self.assertIn(kept, self.parallel, kept)


@unittest.skipUnless(sys.platform == 'darwin' and Path('/Library/Developer/CommandLineTools/usr/bin/swiftc').exists(),
                     'Command Line Tools swiftc required')
class TypecheckTests(unittest.TestCase):
    def test_helper_sources_typecheck(self):
        """The same source list as helper/build.sh, typecheck only: nothing is built or signed."""
        build = (HELPER / 'build.sh').read_text()
        line = build[build.index('SWIFT_ARGS=('):]
        line = line[:line.index('\n')]
        names = [token.strip('"') for token in line.split() if token.strip('"').endswith('.swift')]
        sources = []
        for name in names:
            if name.startswith('$STAGE/'):
                base = name[len('$STAGE/'):]
                sources.append('HaejoHelper.swift' if base == 'main.swift' else base)
            else:
                sources.append(name)
        sdks = sorted(Path('/Library/Developer/CommandLineTools/SDKs').glob('MacOSX*.sdk'))
        self.assertTrue(sdks)
        with tempfile.TemporaryDirectory(prefix='haejo-helper-typecheck-') as folder:
            files = []
            for name in sources:
                path = (HELPER / name).resolve()
                if name == 'HaejoHelper.swift':
                    target = Path(folder) / 'main.swift'
                    target.write_text(path.read_text())
                    files.append(str(target))
                else:
                    files.append(str(path))
            result = subprocess.run(['/Library/Developer/CommandLineTools/usr/bin/swiftc', '-typecheck',
                                     '-sdk', str(sdks[-1]), *files],
                                    capture_output=True, text=True, timeout=600)
        self.assertEqual(0, result.returncode, result.stderr[-4000:])


if __name__ == '__main__':
    unittest.main()
