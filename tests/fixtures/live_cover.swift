// Synthetic checks of HaejoLiveCover (helper/LiveDirective.swift), built with
// a copy of that file in a temporary folder by tests/test_live_cover.py.
// Made-up window rows only: no window server, AX, window or event.

import Foundation
import CoreGraphics

var out: [String: Any] = [:]

let target: UInt32 = 77, pid: Int32 = 501, haejo: Int32 = 900, other: Int32 = 700
let window = CGRect(x: 100, y: 100, width: 800, height: 600)
let field = CGRect(x: 300, y: 300, width: 160, height: 28)
let pair = CGRect(x: 300, y: 360, width: 90, height: 30)

func row(_ number: Any?, pid: Any? = NSNumber(value: 700), layer: Any? = NSNumber(value: 0),
         alpha: Any? = NSNumber(value: 1.0), _ bounds: CGRect?, onscreen: Any? = kCFBooleanTrue as Any,
         extra: [String: Any] = [:]) -> [String: Any] {
    var d: [String: Any] = [:]
    if let number { d[kCGWindowNumber as String] = number }
    if let pid { d[kCGWindowOwnerPID as String] = pid }
    if let layer { d[kCGWindowLayer as String] = layer }
    if let alpha { d[kCGWindowAlpha as String] = alpha }
    if let bounds { d[kCGWindowBounds as String] = bounds.dictionaryRepresentation as NSDictionary }
    if let onscreen { d[kCGWindowIsOnscreen as String] = onscreen }
    for (k, v) in extra { d[k] = v }
    return d
}
func n(_ v: Int) -> NSNumber { NSNumber(value: v) }
func above(_ r: CGRect?, owner: Int32 = other, layer: Int = 0, alpha: Any? = NSNumber(value: 1.0),
           onscreen: Any? = kCFBooleanTrue as Any) -> [String: Any] {
    row(n(5), pid: NSNumber(value: owner), layer: n(layer), alpha: alpha, r, onscreen: onscreen)
}
let me = row(n(Int(target)), pid: NSNumber(value: pid), window)
func v(_ rows: [[String: Any]]?, _ areas: [CGRect] = [field], id: UInt32 = target, p: Int32 = pid) -> String {
    HaejoLiveCover.verdict(rows: rows, windowID: id, pid: p, areas: areas).rawValue
}

var c: [String: String] = [:]
// Plain, apart, behind.
c["only_target"] = v([me])
c["apart"] = v([above(CGRect(x: 600, y: 300, width: 100, height: 100)), me])
c["behind_target"] = v([me, above(field)])
// Overlap and edges.
c["overlap"] = v([above(CGRect(x: 400, y: 280, width: 200, height: 40)), me])
c["touch_right_edge"] = v([above(CGRect(x: 460, y: 300, width: 50, height: 28)), me])
c["touch_top_edge"] = v([above(CGRect(x: 300, y: 250, width: 160, height: 50)), me])
c["touch_corner"] = v([above(CGRect(x: 460, y: 328, width: 10, height: 10)), me])
c["one_point_in"] = v([above(CGRect(x: 459, y: 327, width: 50, height: 50)), me])
c["half_point_in"] = v([above(CGRect(x: 459.5, y: 300, width: 50, height: 28)), me])
// No exception: Haejo's panel and ring, the app's own window, a high layer.
c["haejo_panel"] = v([above(CGRect(x: 250, y: 290, width: 560, height: 220), owner: haejo, layer: 3), me])
c["haejo_ring"] = v([above(field.insetBy(dx: -12, dy: -12), owner: haejo, layer: 3), me])
c["same_app_window"] = v([above(CGRect(x: 280, y: 200, width: 300, height: 200), owner: pid), me])
c["menu_bar_layer"] = v([above(CGRect(x: 0, y: 0, width: 1440, height: 320), owner: 88, layer: 24), me])
// Alpha bounds.
c["alpha_below"] = v([above(field, alpha: NSNumber(value: 0.005)), me])
c["alpha_zero"] = v([above(field, alpha: NSNumber(value: 0.0)), me])
c["alpha_at"] = v([above(field, alpha: NSNumber(value: 0.01)), me])
c["alpha_missing"] = v([above(field, alpha: nil), me])
c["alpha_bool_false"] = v([above(field, alpha: kCFBooleanFalse as Any), me])
c["alpha_negative"] = v([above(field, alpha: NSNumber(value: -1.0)), me])
c["alpha_nan"] = v([above(field, alpha: NSNumber(value: Double.nan)), me])
c["alpha_string"] = v([above(field, alpha: "0" as NSString), me])
// On-screen flag: only an explicit CFBoolean false skips.
c["onscreen_false"] = v([above(field, onscreen: kCFBooleanFalse as Any), me])
c["onscreen_missing"] = v([above(field, onscreen: nil), me])
c["onscreen_number_zero"] = v([above(field, onscreen: NSNumber(value: 0)), me])
c["onscreen_string"] = v([above(field, onscreen: "false" as NSString), me])
// Malformed rows in front cover everything, even far away.
let far = CGRect(x: 0, y: 0, width: 5, height: 5)
c["malformed_no_bounds"] = v([above(nil), me])
c["malformed_number_zero"] = v([row(n(0), far), me])
c["malformed_number_missing"] = v([row(nil, far), me])
c["malformed_number_bool"] = v([row(kCFBooleanTrue as Any, far), me])
c["malformed_number_float"] = v([row(NSNumber(value: 5.5), far), me])
c["malformed_pid_zero"] = v([row(n(5), pid: n(0), far), me])
c["malformed_pid_missing"] = v([row(n(5), pid: nil, far), me])
c["malformed_layer_missing"] = v([row(n(5), layer: nil, far), me])
c["malformed_layer_float"] = v([row(n(5), layer: NSNumber(value: 0.5), far), me])
c["malformed_huge"] = v([above(CGRect(x: 0, y: 0, width: 200_000, height: 5)), me])
c["malformed_nan"] = v([above(CGRect(x: CGFloat.nan, y: 0, width: 5, height: 5)), me])
c["malformed_bounds_string"] = v([row(n(5), nil, extra: [kCGWindowBounds as String: "x"]), me])
c["malformed_zero_size"] = v([above(CGRect(x: 300, y: 300, width: 0, height: 0)), me])
// The pinned window itself.
c["no_rows"] = v(nil)
c["target_missing"] = v([above(far)])
c["target_twice"] = v([me, me])
c["owner_mismatch"] = v([me], p: 502)
c["target_layer_3"] = v([row(n(Int(target)), pid: NSNumber(value: pid), layer: n(3), window)])
c["target_offscreen"] = v([row(n(Int(target)), pid: NSNumber(value: pid), window, onscreen: kCFBooleanFalse as Any)])
c["target_onscreen_missing"] = v([row(n(Int(target)), pid: NSNumber(value: pid), window, onscreen: nil)])
c["target_onscreen_number"] = v([row(n(Int(target)), pid: NSNumber(value: pid), window, onscreen: NSNumber(value: 1))])
c["target_transparent"] = v([row(n(Int(target)), pid: NSNumber(value: pid), alpha: NSNumber(value: 0.0), window)])
c["target_alpha_missing"] = v([row(n(Int(target)), pid: NSNumber(value: pid), alpha: nil, window)])
c["target_no_bounds"] = v([row(n(Int(target)), pid: NSNumber(value: pid), nil)])
c["window_id_zero"] = v([me], id: 0)
c["pid_zero"] = v([me], p: 0)
c["too_many_rows"] = v(Array(repeating: above(far.offsetBy(dx: 2000, dy: 2000)), count: HaejoLiveCover.maxRows) + [me])
// Areas.
c["areas_empty"] = v([me], [])
c["area_zero"] = v([me], [CGRect(x: 300, y: 300, width: 0, height: 10)])
c["area_nan"] = v([me], [CGRect(x: CGFloat.nan, y: 300, width: 10, height: 10)])
c["area_outside"] = v([me], [CGRect(x: 850, y: 300, width: 100, height: 10)])
c["area_within_slack"] = v([me], [CGRect(x: 99.5, y: 300, width: 100, height: 10)])
// Submit: the paired field counts too.
c["pair_covered"] = v([above(pair.insetBy(dx: 10, dy: 10)), me], [field, pair])
c["pair_clear"] = v([above(CGRect(x: 600, y: 600, width: 10, height: 10)), me], [field, pair])
// Scroll core.
let area = CGRect(x: 100, y: 150, width: 800, height: 550)
let core = HaejoLiveCover.core(of: area)!
c["core_bottom_strip"] = v([above(CGRect(x: 220, y: 520, width: 560, height: 260), owner: haejo, layer: 3), me], [core])
c["core_covered"] = v([above(CGRect(x: 220, y: 420, width: 560, height: 260), owner: haejo, layer: 3), me], [core])
c["core_touch"] = v([above(CGRect(x: 100, y: core.maxY, width: 800, height: 100), owner: haejo, layer: 3), me], [core])
out["verdicts"] = c

// Names and any other key change nothing.
let named: [String: Any] = [kCGWindowName as String: "x", kCGWindowOwnerName as String: "y",
                            kCGWindowSharingState as String: NSNumber(value: 0), kCGWindowMemoryUsage as String: n(1)]
var same = true
for rows in [[me], [above(field), me], [above(far), me], [above(nil), me]] {
    if v(rows) != v(rows.map { $0.merging(named) { a, _ in a } }) { same = false }
    if rows.map(HaejoLiveCover.row) != rows.map({ HaejoLiveCover.row($0.merging(named) { a, _ in a }) }) { same = false }
}
out["names_ignored"] = same
out["keys"] = HaejoLiveCover.keys

func rect(_ r: CGRect?) -> [Double]? { r.map { [Double($0.minX), Double($0.minY), Double($0.width), Double($0.height)] } }
out["core"] = [rect(core), rect(HaejoLiveCover.core(of: CGRect(x: 0, y: 0, width: 30, height: 200))),
               rect(HaejoLiveCover.core(of: nil)), rect(HaejoLiveCover.core(of: CGRect(x: 0, y: 0, width: 0, height: 9)))]
    .map { $0 as Any? ?? NSNull() }
func areas(_ a: [CGRect]?) -> Any { a.map { $0.map { rect($0)! } } ?? NSNull() }
out["control_areas"] = [
    "amount": areas(HaejoLiveCover.controlAreas(kind: .amount, control: field, paired: nil)),
    "amount_ignores_pair": areas(HaejoLiveCover.controlAreas(kind: .amount, control: field, paired: pair)),
    "amount_no_frame": areas(HaejoLiveCover.controlAreas(kind: .amount, control: nil, paired: nil)),
    "submit": areas(HaejoLiveCover.controlAreas(kind: .submit, control: field, paired: pair)),
    "submit_no_pair": areas(HaejoLiveCover.controlAreas(kind: .submit, control: field, paired: nil)),
    "submit_no_frame": areas(HaejoLiveCover.controlAreas(kind: .submit, control: nil, paired: pair)),
    "scroll": areas(HaejoLiveCover.controlAreas(kind: .scroll, control: field, paired: nil)),
]

// clear(): the stop before and after the one list read, no areas, no list.
final class Box<T> { var value: T; init(_ v: T) { value = v } }
var cl: [String: Any] = [:]
let reads = Box(0)
func list(_ rows: [[String: Any]]?, then: (() -> Void)? = nil) -> () -> [[String: Any]]? {
    { reads.value += 1; then?(); return rows }
}
cl["clear"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: list([me]), stopped: { false })
cl["covered"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: list([above(field), me]), stopped: { false })
cl["unknown"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: list(nil), stopped: { false })
reads.value = 0
cl["no_areas"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: nil, list: list([me]), stopped: { false })
cl["stopped_before"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: list([me]), stopped: { true })
cl["reads_when_refused_early"] = reads.value
let stopLate = Box(false)
cl["stopped_during"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field],
                                            list: list([me], then: { stopLate.value = true }), stopped: { stopLate.value })
out["clear"] = cl

// The guard as liveAct and liveScrollAct build it: front, then the cover.
let E = "0123456789abcdef0123456789abcdef", B = String(repeating: "b", count: 64)
var gd: [String: Any] = [:]
func guarded(front: Bool = true, rows: Box<[[String: Any]]?>, duringRead: (() -> Void)? = nil,
             stop: Box<Bool> = Box(false), bindingReads: Box<Int> = Box(0), listReads: Box<Int> = Box(0)) -> String {
    let g = HaejoLiveGuard(stopped: { stop.value }, callerGone: { false }, currentEpoch: { E },
                           observationCurrent: { true }, scopeCurrent: { true },
                           foreground: { front && HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field, pair],
                                                                       list: { listReads.value += 1; return rows.value },
                                                                       stopped: { stop.value }) },
                           freshBinding: { bindingReads.value += 1; duringRead?(); return B })
    return g.problem(epoch: E, binding: B) ?? "ok"
}
let clearRows: [[String: Any]]? = [me]
let coverRows: [[String: Any]]? = [above(pair), me]
let lr = Box(0), br = Box(0)
gd["ok"] = guarded(rows: Box(clearRows), bindingReads: br, listReads: lr)
gd["ok_list_reads"] = lr.value
gd["ok_binding_reads"] = br.value
let br2 = Box(0)
gd["covered_first"] = guarded(rows: Box(coverRows), bindingReads: br2)
gd["covered_first_binding_reads"] = br2.value
let lr3 = Box(0)
gd["not_front_skips_list"] = guarded(front: false, rows: Box(clearRows), listReads: lr3)
gd["not_front_list_reads"] = lr3.value
let late = Box<[[String: Any]]?>(clearRows)
gd["covered_during_read"] = guarded(rows: late, duringRead: { late.value = coverRows })
let gone = Box<[[String: Any]]?>(clearRows)
gd["list_gone_during_read"] = guarded(rows: gone, duringRead: { gone.value = nil })
let stop = Box(false), stopRows = Box<[[String: Any]]?>(clearRows)
gd["stop_during_read_wins"] = guarded(rows: stopRows, duringRead: { stop.value = true; stopRows.value = coverRows }, stop: stop)
out["guard"] = gd

// R4: the passive full-display Dock row of macOS 27. Made-up facts, rows,
// clock and hits only; nothing is installed until the very end.
out["installed_by_default"] = HaejoLiveCover.installed != nil
let dockPid: Int32 = 333
let screenFrame = CGRect(x: 0, y: 0, width: 1440, height: 900)
let workArea = CGRect(x: 0, y: 33, width: 1440, height: 800)
let goodDock = HaejoLiveCover.Dock(processes: 1, pid: dockPid, bundleID: "com.apple.dock",
                                   bundlePath: "/System/Library/CoreServices/Dock.app",
                                   executablePath: "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock",
                                   processPath: "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock",
                                   terminated: false, active: false)
let goodPlatform = HaejoLiveCover.Platform(major: 27, frontPID: pid, dock: goodDock,
                                           displays: [HaejoLiveCover.Display(frame: screenFrame, work: workArea)])
func dockRow(_ bounds: CGRect? = screenFrame, number: Any? = n(9), owner: Int32 = dockPid, layer: Int = 20,
             alpha: Any? = NSNumber(value: 1.0), onscreen: Any? = kCFBooleanTrue as Any) -> [String: Any] {
    row(number, pid: NSNumber(value: owner), layer: n(layer), alpha: alpha, bounds, onscreen: onscreen)
}
let clock = Box(0.0), hits = Box(0), platformReads = Box(0), listReads = Box(0)
func dv(_ rows: [[String: Any]]?, _ areas: [CGRect] = [field], platform: HaejoLiveCover.Platform? = goodPlatform,
        second: HaejoLiveCover.Platform?? = nil, hit: @escaping (Int, CGPoint) -> Bool? = { _, _ in true },
        tick: Double = 0, relist: [[String: Any]]?? = nil, stopAtHit: Int? = nil, useReads: Bool = true) -> String {
    hits.value = 0; platformReads.value = 0; listReads.value = 0; clock.value = 0
    let stop = Box(false)
    let reads = HaejoLiveCover.DockReads(
        platform: {
            platformReads.value += 1
            if platformReads.value > 1, let second { return second }
            return platform
        },
        onTop: { id, p, point in
            guard id == target, p == pid else { return nil }
            hits.value += 1
            clock.value += tick
            if let stopAtHit, hits.value == stopAtHit { stop.value = true }
            return hit(hits.value, point)
        },
        now: { clock.value })
    let current = rows
    return HaejoLiveCover.screened(rows: current, windowID: target, pid: pid, areas: areas,
                                   reads: useReads ? reads : nil,
                                   relist: { listReads.value += 1; if let relist { return relist }; return current },
                                   stopped: { stop.value }).rawValue
}
func with(_ change: (inout HaejoLiveCover.Platform) -> Void) -> HaejoLiveCover.Platform {
    var p = goodPlatform; change(&p); return p
}
func dockWith(_ change: (inout HaejoLiveCover.Dock) -> Void) -> HaejoLiveCover.Platform {
    with { change(&$0.dock) }
}
var dk: [String: String] = [:]
var dkCounts: [String: [Int]] = [:]
func record(_ name: String, _ verdict: String) {
    dk[name] = verdict
    dkCounts[name] = [platformReads.value, hits.value, listReads.value]
}
let dockRows = [dockRow(), me]
// The one rule that passes, and the R3 paths it leaves alone.
record("dock_ok", dv(dockRows))
record("dock_ok_submit", dv(dockRows, [field, pair]))
record("dock_ok_scroll_core", dv(dockRows, [core]))
record("dock_no_reads", dv(dockRows, useReads: false))
record("plain_clear_reads_nothing", dv([me]))
record("plain_unknown_reads_nothing", dv([dockRow()]))
record("dock_r3_default", HaejoLiveCover.verdict(rows: dockRows, windowID: target, pid: pid, areas: [field]).rawValue)
record("dock_platform_nil", dv(dockRows, platform: nil))
// Platform and Dock process facts.
record("os_26", dv(dockRows, platform: with { $0.major = 26 }))
record("os_28", dv(dockRows, platform: with { $0.major = 28 }))
record("two_docks", dv(dockRows, platform: dockWith { $0.processes = 2 }))
record("no_dock_process", dv(dockRows, platform: dockWith { $0.processes = 0 }))
record("dock_pid_missing", dv(dockRows, platform: dockWith { $0.pid = nil }))
record("dock_pid_is_target", dv([dockRow(owner: pid), me], platform: dockWith { $0.pid = pid }))
record("dock_pid_other", dv(dockRows, platform: dockWith { $0.pid = 334 }))
record("bundle_id_wrong", dv(dockRows, platform: dockWith { $0.bundleID = "com.apple.Dock" }))
record("bundle_id_missing", dv(dockRows, platform: dockWith { $0.bundleID = nil }))
record("bundle_path_wrong", dv(dockRows, platform: dockWith { $0.bundlePath = "/Applications/Dock.app" }))
record("bundle_path_slash", dv(dockRows, platform: dockWith { $0.bundlePath = "/System/Library/CoreServices/Dock.app/" }))
record("executable_wrong", dv(dockRows, platform: dockWith { $0.executablePath = "/tmp/Dock" }))
record("executable_missing", dv(dockRows, platform: dockWith { $0.executablePath = nil }))
record("kernel_path_wrong", dv(dockRows, platform: dockWith { $0.processPath = "/private/tmp/Dock.app/Contents/MacOS/Dock" }))
record("kernel_path_missing", dv(dockRows, platform: dockWith { $0.processPath = nil }))
record("dock_terminated", dv(dockRows, platform: dockWith { $0.terminated = true }))
record("dock_terminated_unknown", dv(dockRows, platform: dockWith { $0.terminated = nil }))
record("dock_active", dv(dockRows, platform: dockWith { $0.active = true }))
record("dock_active_unknown", dv(dockRows, platform: dockWith { $0.active = nil }))
record("front_is_dock", dv(dockRows, platform: with { $0.frontPID = dockPid }))
record("front_other", dv(dockRows, platform: with { $0.frontPID = 700 }))
record("front_unknown", dv(dockRows, platform: with { $0.frontPID = nil }))
// The row itself.
record("row_other_owner", dv([dockRow(owner: 700), me]))
record("row_layer_19", dv([dockRow(layer: 19), me]))
record("row_layer_21", dv([dockRow(layer: 21), me]))
record("row_layer_0", dv([dockRow(layer: 0), me]))
record("row_shifted", dv([dockRow(screenFrame.offsetBy(dx: 1, dy: 0)), me]))
record("row_shifted_half", dv([dockRow(screenFrame.offsetBy(dx: 0, dy: 0.5)), me]))
record("row_partial", dv([dockRow(CGRect(x: 0, y: 0, width: 1440, height: 899)), me]))
record("row_larger", dv([dockRow(screenFrame.insetBy(dx: -1, dy: -1)), me]))
record("row_twice", dv([dockRow(), dockRow(number: n(10)), me]))
record("row_twice_apart", dv([dockRow(), me, dockRow(number: n(10))]))
record("row_alpha_missing", dv([dockRow(alpha: nil), me]))
record("row_onscreen_missing", dv([dockRow(onscreen: nil), me]))
record("row_onscreen_number", dv([dockRow(onscreen: NSNumber(value: 1)), me]))
record("row_number_missing", dv([dockRow(number: nil), me]))
record("row_bounds_missing", dv([dockRow(nil), me]))
// Real obstacles stay: anything else over the control, before or behind the Dock row.
record("obstacle_in_front", dv([above(field), dockRow(), me]))
record("obstacle_behind_dock", dv([dockRow(), above(field), me]))
record("obstacle_full_frame_other_app", dv([dockRow(), above(screenFrame, owner: other, layer: 20), me]))
record("obstacle_haejo_panel", dv([dockRow(), above(field.insetBy(dx: -12, dy: -12), owner: haejo, layer: 3), me]))
record("obstacle_dock_strip", dv([dockRow(), dockRow(CGRect(x: 200, y: 290, width: 1000, height: 70), number: n(11)), me]))
record("malformed_row_with_dock", dv([dockRow(), above(nil), me]))
// Displays: one exact match, the area inside its work area.
record("no_displays", dv(dockRows, platform: with { $0.displays = [] }))
record("area_in_menu", dv(dockRows, [CGRect(x: 300, y: 101, width: 160, height: 28).offsetBy(dx: 0, dy: 0)],
                          platform: with { $0.displays = [HaejoLiveCover.Display(frame: screenFrame,
                                                                                    work: CGRect(x: 0, y: 120, width: 1440, height: 700))] }))
record("area_on_physical_dock", dv(dockRows, platform: with { $0.displays = [HaejoLiveCover.Display(frame: screenFrame,
                                                                    work: CGRect(x: 0, y: 33, width: 1440, height: 260))] }))
record("work_is_frame", dv(dockRows, platform: with { $0.displays = [HaejoLiveCover.Display(frame: screenFrame, work: screenFrame)] }))
record("work_outside_frame", dv(dockRows, platform: with { $0.displays = [HaejoLiveCover.Display(frame: screenFrame,
                                                                 work: CGRect(x: 0, y: 33, width: 1500, height: 800))] }))
record("display_twice", dv(dockRows, platform: with { let same = $0.displays; $0.displays += same }))
record("displays_overlap", dv(dockRows, platform: with { $0.displays.append(HaejoLiveCover.Display(
    frame: CGRect(x: 1000, y: 0, width: 1440, height: 900), work: CGRect(x: 1000, y: 33, width: 1440, height: 800))) }))
record("display_malformed", dv(dockRows, platform: with { $0.displays = [HaejoLiveCover.Display(
    frame: CGRect(x: 0, y: 0, width: CGFloat.nan, height: 900), work: workArea)] }))
record("second_display_ok", dv(dockRows, platform: with { $0.displays.append(HaejoLiveCover.Display(
    frame: CGRect(x: 1440, y: 0, width: 1920, height: 1080), work: CGRect(x: 1440, y: 25, width: 1920, height: 1055))) }))
// The affected display has no exact row (only a partial one over the
// control); the other display's exact row grants nothing.
let sideDisplay = HaejoLiveCover.Display(frame: CGRect(x: 1440, y: 0, width: 1920, height: 1080),
                                         work: CGRect(x: 1440, y: 25, width: 1920, height: 1055))
record("row_on_other_display", dv([dockRow(sideDisplay.frame), dockRow(CGRect(x: 0, y: 0, width: 1440, height: 899), number: n(10)), me],
                                  platform: with { $0.displays.append(sideDisplay) }))
// One exact row per display: only the affected display's is disregarded.
record("row_per_display", dv([dockRow(sideDisplay.frame), dockRow(number: n(10)), me],
                             platform: with { $0.displays.append(sideDisplay) }))
record("row_alpha_half", dv([dockRow(alpha: NSNumber(value: 0.5)), me]))
record("row_alpha_near_one", dv([dockRow(alpha: NSNumber(value: 0.999)), me]))
// A display without a menu bar: the Dock taken out at the bottom is chrome.
record("dock_bottom_only", dv(dockRows, platform: with { $0.displays = [HaejoLiveCover.Display(frame: screenFrame,
                                                                     work: CGRect(x: 0, y: 0, width: 1440, height: 850))] }))

// The real two-display desktop, read as AppKit gives it (bottom-left, the
// primary display's bottom at 0) and turned to global top-left points.
let primaryTop: CGFloat = 1440
let deskPrimary = HaejoLiveCover.Display(
    frame: HaejoLiveCover.topLeft(CGRect(x: 0, y: 0, width: 2560, height: 1440), primaryTop: primaryTop),
    work: HaejoLiveCover.topLeft(CGRect(x: 0, y: 0, width: 2560, height: 1410), primaryTop: primaryTop))
let deskSecond = HaejoLiveCover.Display(
    frame: HaejoLiveCover.topLeft(CGRect(x: 0, y: -1440, width: 2560, height: 1440), primaryTop: primaryTop),
    work: HaejoLiveCover.topLeft(CGRect(x: 0, y: -1394, width: 2560, height: 1394), primaryTop: primaryTop))
out["desk_geometry"] = [rect(deskPrimary.frame)!, rect(deskPrimary.work)!, rect(deskSecond.frame)!, rect(deskSecond.work)!]
out["desk_well_formed"] = [HaejoLiveCover.wellFormed(deskPrimary), HaejoLiveCover.withChrome(deskPrimary),
                           HaejoLiveCover.wellFormed(deskSecond), HaejoLiveCover.withChrome(deskSecond),
                           HaejoLiveCover.withChrome(HaejoLiveCover.Display(frame: deskSecond.frame, work: deskSecond.frame))]
func desk(_ displays: [HaejoLiveCover.Display]) -> HaejoLiveCover.Platform {
    with { $0.displays = displays }
}
func desk() -> HaejoLiveCover.Platform { desk([deskPrimary, deskSecond]) }
func pinned(_ frame: CGRect) -> [String: Any] { row(n(Int(target)), pid: NSNumber(value: pid), frame) }
let pRow = dockRow(deskPrimary.frame), sRow = dockRow(deskSecond.frame, number: n(10))
// On the primary display.
record("desk_primary", dv([pRow, sRow, me], platform: desk()))
record("desk_primary_one_row", dv([pRow, me], platform: desk()))
record("desk_primary_second_no_chrome", dv([pRow, sRow, me], platform: desk([deskPrimary,
    HaejoLiveCover.Display(frame: deskSecond.frame, work: deskSecond.frame)])))
record("desk_primary_only_other_row", dv([sRow, dockRow(CGRect(x: 0, y: 0, width: 2560, height: 1439), number: n(11)), me],
                                         platform: desk()))
record("desk_primary_twice", dv([pRow, dockRow(deskPrimary.frame, number: n(11)), sRow, me], platform: desk()))
record("desk_other_twice", dv([pRow, sRow, dockRow(deskSecond.frame, number: n(11)), me], platform: desk()))
record("desk_other_alpha_half", dv([pRow, dockRow(deskSecond.frame, number: n(10), alpha: NSNumber(value: 0.5)), me],
                                   platform: desk()))
record("desk_obstacle", dv([pRow, sRow, above(field), me], platform: desk()))
record("desk_other_app_full_primary", dv([pRow, sRow, above(deskPrimary.frame, owner: other, layer: 20), me], platform: desk()))
record("desk_overlap", dv([pRow, sRow, me], platform: desk([deskPrimary, HaejoLiveCover.Display(
    frame: deskSecond.frame.offsetBy(dx: 0, dy: -1), work: deskSecond.work.offsetBy(dx: 0, dy: -1))])))
record("desk_area_in_menu", dv([pRow, sRow, pinned(CGRect(x: 100, y: 0, width: 800, height: 600))],
                               [CGRect(x: 300, y: 10, width: 100, height: 10)], platform: desk()))
// On the second display: no menu bar, the Dock at its bottom.
let secondWindow = CGRect(x: 100, y: 1600, width: 800, height: 600)
let secondField = CGRect(x: 300, y: 1800, width: 160, height: 28)
record("desk_second", dv([sRow, pRow, pinned(secondWindow)], [secondField], platform: desk()))
record("desk_second_no_chrome", dv([sRow, pRow, pinned(secondWindow)], [secondField], platform: desk([deskPrimary,
    HaejoLiveCover.Display(frame: deskSecond.frame, work: deskSecond.frame)])))
record("desk_second_only_primary_row", dv([pRow, dockRow(CGRect(x: 0, y: 1440, width: 2560, height: 1439), number: n(11)),
                                           pinned(secondWindow)], [secondField], platform: desk()))
let lowWindow = CGRect(x: 100, y: 2400, width: 800, height: 470)
record("desk_second_area_on_dock", dv([sRow, pinned(lowWindow)], [CGRect(x: 300, y: 2840, width: 160, height: 20)],
                                      platform: desk()))
// An area across the two displays belongs to neither.
let acrossWindow = CGRect(x: 100, y: 1300, width: 800, height: 300)
record("desk_cross_display", dv([pRow, sRow, pinned(acrossWindow)], [CGRect(x: 300, y: 1420, width: 160, height: 40)],
                                platform: desk()))
// The whole-screen hits: every point the pinned window, or refused.
record("hit_false_first", dv(dockRows, hit: { i, _ in i != 1 }))
record("hit_false_last", dv(dockRows, hit: { i, _ in i != 9 }))
record("hit_unknown", dv(dockRows, hit: { i, _ in i == 4 ? nil : true }))
record("hit_false_pair", dv(dockRows, [field, pair], hit: { i, _ in i != 14 }))
record("hit_stopped", dv(dockRows, stopAtHit: 3))
record("hit_slow", dv(dockRows, tick: 0.1))
// The fresh confirmation after the hits.
record("confirm_platform_changed", dv(dockRows, second: .some(with { $0.frontPID = 700 })))
record("confirm_platform_gone", dv(dockRows, second: .some(nil)))
record("confirm_rows_covered", dv(dockRows, relist: .some([dockRow(), above(field), me])))
record("confirm_rows_gone", dv(dockRows, relist: .some(nil)))
record("confirm_dock_row_renumbered", dv(dockRows, relist: .some([dockRow(number: n(12)), me])))
record("confirm_window_moved", dv(dockRows, relist: .some([dockRow(), row(n(Int(target)), pid: NSNumber(value: pid),
                                                                      window.offsetBy(dx: 1, dy: 0))])))
out["dock"] = dk
out["dock_counts"] = dkCounts

// Points asked: the nine of each area, inside it, in the pinned window.
var asked: [CGPoint] = []
_ = HaejoLiveCover.screened(rows: dockRows, windowID: target, pid: pid, areas: [field, pair],
                            reads: HaejoLiveCover.DockReads(platform: { goodPlatform },
                                                            onTop: { _, _, p in asked.append(p); return true },
                                                            now: { 0 }),
                            relist: { dockRows }, stopped: { false })
out["dock_points"] = [asked.count, asked.prefix(9).allSatisfy { field.contains($0) } ? 1 : 0,
                      asked.suffix(9).allSatisfy { pair.contains($0) } ? 1 : 0]
out["top_left"] = rect(HaejoLiveCover.topLeft(CGRect(x: 1440, y: -180, width: 1920, height: 1080), primaryTop: 900))!

// clear() with reads: the list read once more only for the second look.
var dc: [String: Any] = [:]
let dockReads = HaejoLiveCover.DockReads(platform: { goodPlatform }, onTop: { _, _, _ in true }, now: { 0 })
let dlr = Box(0)
dc["dock_ok"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: { dlr.value += 1; return dockRows },
                                     reads: dockReads, stopped: { false })
dc["dock_ok_list_reads"] = dlr.value
dlr.value = 0
dc["plain_ok"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: { dlr.value += 1; return [me] },
                                      reads: dockReads, stopped: { false })
dc["plain_ok_list_reads"] = dlr.value
dlr.value = 0
dc["dock_stopped"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: { dlr.value += 1; return dockRows },
                                          reads: dockReads, stopped: { true })
dc["dock_stopped_list_reads"] = dlr.value
dc["dock_hit_false"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: { dockRows },
                                            reads: HaejoLiveCover.DockReads(platform: { goodPlatform },
                                                                            onTop: { _, _, _ in false }, now: { 0 }),
                                            stopped: { false })
dc["dock_no_reads"] = HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: { dockRows }, stopped: { false })
out["dock_clear"] = dc

// verdict(list:) as the scroll reader asks it: the confirmation is a fresh
// read of the list, never the first rows again.
var fr: [String: Any] = [:]
func fresh(_ first: [[String: Any]]?, then: [[String: Any]]?, reads r: HaejoLiveCover.DockReads?) -> (String, Int) {
    let count = Box(0)
    let verdict = HaejoLiveCover.verdict(list: { () -> [[String: Any]]? in
                                             count.value += 1
                                             return count.value == 1 ? first : then },
                                         windowID: target, pid: pid, areas: [field], reads: r)
    return (verdict.rawValue, count.value)
}
let freshCases: [(String, [[String: Any]]?, [[String: Any]]?)] = [
    ("dock_ok", dockRows, dockRows), ("covered_after", dockRows, [dockRow(), above(field), me]),
    ("gone_after", dockRows, nil), ("moved_after", dockRows, [dockRow(), pinned(window.offsetBy(dx: 1, dy: 0))]),
    ("plain", [me], [above(field), me]), ("plain_covered", [above(field), me], [me])]
for (name, first, then) in freshCases {
    let (verdict, count) = fresh(first, then: then, reads: dockReads)
    fr[name] = verdict
    fr[name + "_reads"] = count
}
let (noReads, noReadsCount) = fresh(dockRows, then: dockRows, reads: nil)
fr["no_reads"] = noReads
fr["no_reads_reads"] = noReadsCount
// The rows-only form confirms with the same rows (synthetic use only).
fr["stale_rows_form"] = HaejoLiveCover.verdict(rows: dockRows, windowID: target, pid: pid, areas: [field],
                                               reads: dockReads).rawValue
out["fresh_list"] = fr

// Last: the helper's install, once; the default verdict then uses it.
HaejoLiveCover.install(dockReads)
HaejoLiveCover.install(HaejoLiveCover.DockReads(platform: { nil }, onTop: { _, _, _ in false }, now: { 0 }))
out["installed_default"] = [
    "dock": HaejoLiveCover.verdict(rows: dockRows, windowID: target, pid: pid, areas: [field]).rawValue,
    "obstacle": HaejoLiveCover.verdict(rows: [dockRow(), above(field), me], windowID: target, pid: pid, areas: [field]).rawValue,
    "plain": HaejoLiveCover.verdict(rows: [me], windowID: target, pid: pid, areas: [field]).rawValue,
    "clear": HaejoLiveCover.clear(windowID: target, pid: pid, areas: [field], list: { dockRows }, stopped: { false }) ? "clear" : "refused",
]

print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
