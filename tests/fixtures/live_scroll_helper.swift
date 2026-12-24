// Test-only: the helper's Live vertical scroll (helper/LiveDirective.swift,
// HaejoLiveScroll) fed made-up elements. Compiled together with the REAL
// LiveDirective.swift; no AX tree, app, screen, pointer or input is touched.
// Prints one JSON object of named results; tests/test_live_scroll_helper.py
// judges them.

import ApplicationServices
import CoreGraphics
import Foundation

var results: [String: Any] = [:]
let truncationLike = "… (트리가 커서 여기서 잘렸습니다)"
func put(_ name: String, _ value: Any) { results[name] = value }

let E = String(repeating: "ab", count: 16)
let pid: Int32 = 42
let windowFrame = CGRect(x: 0, y: 0, width: 800, height: 600)

// MARK: - A made-up window

/// The pinned window's number in the made-up window server list.
let coverWindow: UInt32 = 77
/// One window server row with the six keys HaejoLiveCover reads.
func coverRow(_ number: UInt32, pid: Int32, _ bounds: CGRect, layer: Int = 0, alpha: Double = 1) -> [String: Any] {
    [kCGWindowNumber as String: NSNumber(value: number), kCGWindowOwnerPID as String: NSNumber(value: pid),
     kCGWindowLayer as String: NSNumber(value: layer), kCGWindowAlpha as String: NSNumber(value: alpha),
     kCGWindowBounds as String: bounds.dictionaryRepresentation as NSDictionary,
     kCGWindowIsOnscreen as String: kCFBooleanTrue as Any]
}

/// Node ids: 0 application, 1 pinned window, 10 the main area, 11 its
/// vertical bar, 12 its horizontal bar, 13 its web area, 14 page content.
final class World {
    var role: [Int: String] = [0: "AXApplication", 1: "AXWindow", 10: "AXScrollArea", 11: "AXScrollBar",
                               12: "AXScrollBar", 13: "AXWebArea", 14: "AXGroup"]
    var parent: [Int: Int] = [1: 0, 10: 1, 11: 10, 12: 10, 13: 10, 14: 13]
    var unreadableParent: Set<Int> = []
    var frames: [Int: CGRect] = [10: CGRect(x: 0, y: 100, width: 800, height: 500),
                                 11: CGRect(x: 785, y: 100, width: 15, height: 500)]
    var kids: [Int: [Int]?] = [10: [13, 11, 12]]
    var orientation: [Int: String] = [11: "AXVerticalOrientation", 12: "AXHorizontalOrientation"]
    var value: [Int: CFTypeRef] = [11: NSNumber(value: 0.42), 12: NSNumber(value: 0.0)]
    var settable: Set<Int> = [11, 12]
    /// AXEnabled as read: true, false, or absent (nil: unreadable or not a boolean).
    var enabled: [Int: Bool] = [11: true, 12: true]
    var owners: [Int: Int32] = [:]
    var pages: [Int: String] = [13: "http://127.0.0.1:9123/long"]
    var hit: Int? = 14
    /// The target app's own hit (bounded per call); `appHitLate` makes it overrun.
    var appHit: Int? = 14
    var appHitLate = false
    var withoutAppHit = false
    var appHits = 0
    var window = 1
    /// Element index → node (a broad list: not every node is an area), the
    /// walk's scroll areas as indices into it (nil: the walk was not whole),
    /// and the count `observe` is told (nil: the list's own).
    var nodes: [Int] = [1, 10, 11, 13, 14]
    var areas: [Int]? = [1]
    var count: Int? = nil
    /// Every time `observe` looks an index up.
    var nodeCalls = 0
    // Time and stops: every read moves the clock by `cost`; after `lateAt`
    // reads the clock is past any deadline; after `stopAt` reads, stopped.
    var t = 100.0
    var reads = 0
    var lateAt = Int.max
    var stopAt = Int.max
    var hits = 0
    var hitReadAt = 0
    var barReadAt = 0
    /// The window server's rows, front to back, judged by the REAL
    /// HaejoLiveCover.verdict (nil: no list). Default: the pinned window alone.
    var rows: [[String: Any]]? = [coverRow(coverWindow, pid: pid, windowFrame)]
    var withoutWindows = false
    var windowsLate = false
    var windowsCalls = 0
    var windowsReadAt = 0
    var windowsArea: CGRect? = nil

    func tick() {
        reads += 1
        t += 0.001
        if reads >= lateAt { t += 100 }
    }
    var stopped: Bool { reads >= stopAt }

    var reader: HaejoLiveScroll.Reader<Int> {
        let ancestry = HaejoLiveAncestry.Reader<Int>(
            step: { node, _ in
                self.tick()
                let r = self.role[node]
                if self.unreadableParent.contains(node) { return (r, .failed) }
                if let p = self.parent[node] { return (r, .parent(p)) }
                return (r, node == 0 ? .top : .failed)
            },
            isWindow: { $0 == self.window },
            same: { $0 == $1 },
            identity: { $0 &* 7919 },
            page: { node, _ in self.tick(); return self.pages[node] },
            frame: { node, _ in self.tick(); return self.frames[node] })
        return HaejoLiveScroll.Reader<Int>(
            ancestry: ancestry,
            area: { node, _ in self.tick(); return (self.role[node], self.frames[node]) },
            children: { node, _ in self.tick(); return self.kids[node] ?? nil },
            bar: { node, _ in
                self.tick()
                if node == 11 { self.barReadAt = self.reads }
                return HaejoLiveScroll.BarRead(orientation: self.orientation[node], value: self.value[node],
                                               settable: self.settable.contains(node), frame: self.frames[node],
                                               enabled: self.enabled[node])
            },
            owner: { self.owners[$0] ?? pid },
            hit: { _, _ in self.tick(); self.hits += 1; self.hitReadAt = self.reads; return self.hit },
            appHit: withoutAppHit ? nil : { _, _ in
                self.tick(); self.appHits += 1
                if self.appHitLate { self.t += 100 }
                return self.appHit
            },
            windows: withoutWindows ? nil : { area in
                self.tick(); self.windowsCalls += 1; self.windowsReadAt = self.reads; self.windowsArea = area
                if self.windowsLate { self.t += 100 }
                return HaejoLiveCover.verdict(rows: self.rows, windowID: coverWindow, pid: pid, areas: [area])
            })
    }

    func observe(foreground: Bool = true, reader custom: HaejoLiveScroll.Reader<Int>? = nil) -> HaejoLiveScroll.Read<Int> {
        let deadline = t + HaejoLive.readSeconds
        return HaejoLiveScroll.observe(areas: areas, count: count ?? nodes.count, foreground: foreground,
                                       node: { self.nodeCalls += 1; return self.nodes[$0] }, window: windowFrame, pid: pid,
                                       reader: custom ?? reader, now: { self.t }, deadline: deadline,
                                       stopped: { self.stopped })
    }

    func examine(index: Int = 1, node: Int = 10) -> HaejoLiveScroll.Read<Int> {
        let deadline = t + HaejoLive.recheckSeconds
        return HaejoLiveScroll.examine(index: index, node: node, window: windowFrame, pid: pid, reader: reader,
                                       now: { self.t }, deadline: deadline, stopped: { self.stopped })
    }
}

func status(_ change: (World) -> Void = { _ in }, foreground: Bool = true) -> String {
    let world = World()
    change(world)
    return world.observe(foreground: foreground).status.rawValue
}

// MARK: - Observation statuses

var statuses: [String: String] = [:]
statuses["base"] = status()
statuses["walk_incomplete"] = status { $0.areas = nil }
statuses["walk_incomplete_and_not_front"] = status({ $0.areas = nil }, foreground: false)
statuses["not_front"] = status(foreground: false)
statuses["no_scroll_area"] = status { $0.areas = [] }
statuses["minor_only"] = status { $0.frames[10] = CGRect(x: 0, y: 100, width: 400, height: 480) }
// Exactly half the window's area, and a hair under.
statuses["exact_half"] = status {
    $0.frames[10] = CGRect(x: 0, y: 300, width: 800, height: 300)
    $0.frames[11] = CGRect(x: 785, y: 300, width: 15, height: 300)
}
statuses["just_under_half"] = status { $0.frames[10] = CGRect(x: 0, y: 301, width: 800, height: 299) }
// Two main areas side by side, and a large one inside another large one.
func twoAreas(_ world: World, inner: CGRect, outer: CGRect) {
    world.role[20] = "AXScrollArea"; world.parent[20] = 1; world.frames[20] = outer; world.frames[10] = inner
    world.nodes.append(20); world.areas?.append(5)
}
statuses["two_main"] = status {
    twoAreas($0, inner: CGRect(x: 0, y: 0, width: 800, height: 300), outer: CGRect(x: 0, y: 300, width: 800, height: 300))
}
statuses["inner_large_in_outer"] = status {
    twoAreas($0, inner: CGRect(x: 0, y: 50, width: 800, height: 500), outer: windowFrame)
    $0.parent[10] = 20
}
statuses["one_main_one_sidebar"] = status {
    twoAreas($0, inner: CGRect(x: 200, y: 0, width: 600, height: 600), outer: CGRect(x: 0, y: 0, width: 200, height: 600))
}
statuses["straddle"] = status { $0.frames[10] = CGRect(x: -100, y: 100, width: 900, height: 500) }
statuses["hinted_role_mismatch"] = status { $0.role[10] = "AXGroup" }
statuses["area_frame_unreadable"] = status { $0.frames[10] = nil }
for layer in ["AXPopover", "AXSheet", "AXMenu", "AXDrawer"] {
    statuses["path_" + layer] = status { $0.role[30] = layer; $0.parent[30] = 1; $0.parent[10] = 30 }
}
statuses["path_scroll_ancestor"] = status { $0.role[30] = "AXScrollArea"; $0.parent[30] = 1; $0.parent[10] = 30 }
statuses["path_web_ancestor"] = status { $0.role[30] = "AXWebArea"; $0.parent[30] = 1; $0.parent[10] = 30 }
statuses["path_failed"] = status { $0.unreadableParent = [10] }
statuses["path_not_pinned_window"] = status { $0.window = 99 }
statuses["path_cycle"] = status { $0.parent[1] = 10 }
statuses["area_owner_other"] = status { $0.owners[10] = 7 }
statuses["no_bar"] = status { $0.kids[10] = [13] }
statuses["no_children"] = status { $0.kids[10] = .some([]) }
statuses["horizontal_only"] = status { $0.kids[10] = [13, 12] }
statuses["two_vertical"] = status { $0.kids[10] = [13, 11, 15]; $0.role[15] = "AXScrollBar"; $0.parent[15] = 10
    $0.orientation[15] = "AXVerticalOrientation"; $0.value[15] = NSNumber(value: 0.1); $0.settable.insert(15)
    $0.frames[15] = CGRect(x: 0, y: 0, width: 10, height: 10) }
statuses["orientation_unreadable"] = status { $0.orientation[11] = nil }
statuses["orientation_other"] = status { $0.orientation[11] = "AXUnknownOrientation" }
statuses["bar_parent_other"] = status { $0.parent[11] = 1 }
statuses["bar_parent_unreadable"] = status { $0.unreadableParent = [11] }
statuses["bar_owner_other"] = status { $0.owners[11] = 7 }
statuses["value_nan"] = status { $0.value[11] = NSNumber(value: Double.nan) }
statuses["value_infinite"] = status { $0.value[11] = NSNumber(value: Double.infinity) }
statuses["value_above"] = status { $0.value[11] = NSNumber(value: 1.0001) }
statuses["value_below"] = status { $0.value[11] = NSNumber(value: -0.0001) }
statuses["value_bool"] = status { $0.value[11] = kCFBooleanTrue }
statuses["value_string"] = status { $0.value[11] = "0.5" as CFString }
statuses["value_missing"] = status { $0.value[11] = nil }
statuses["not_settable"] = status { $0.settable.remove(11) }
statuses["bar_frame_unreadable"] = status { $0.frames[11] = nil }
statuses["children_unreadable"] = status { $0.kids[10] = .some(nil) }
// The area's own direct children: up to 160 read (each strictly), 161 never.
func manyChildren(_ world: World, _ total: Int, web: Bool = true) {
    let extra = (100..<(100 + total - (web ? 2 : 1))).map { world.role[$0] = "AXGroup"; world.parent[$0] = 10; return $0 }
    world.kids[10] = (web ? [13, 11] : [11]) + extra
}
statuses["too_many_children"] = status { manyChildren($0, 161) }
statuses["max_children"] = status { manyChildren($0, 160) }
statuses["forty_one_children"] = status { manyChildren($0, 41) }
statuses["native_fifty_two_children"] = status { manyChildren($0, 52, web: false); $0.hit = 11; $0.appHit = 11 }
statuses["max_children_one_unreadable"] = status { manyChildren($0, 160); $0.role[257] = nil }
statuses["child_role_unreadable"] = status { $0.role[12] = nil }
statuses["two_web_areas"] = status { $0.kids[10] = [13, 11, 16]; $0.role[16] = "AXWebArea"; $0.parent[16] = 10
    $0.pages[16] = "http://127.0.0.1:9123/other" }
statuses["web_url_missing"] = status { $0.pages[13] = nil }
statuses["web_url_empty"] = status { $0.pages[13] = "" }
statuses["native_no_web"] = status { $0.kids[10] = [11, 12]; $0.hit = 11 }
statuses["hit_other_process"] = status { $0.owners[50] = 7; $0.hit = 50 }
statuses["hit_sibling_in_window"] = status { $0.role[40] = "AXGroup"; $0.parent[40] = 1; $0.hit = 40 }
statuses["hit_other_window"] = status { $0.role[41] = "AXWindow"; $0.parent[41] = 0; $0.role[42] = "AXGroup"
    $0.parent[42] = 41; $0.hit = 42 }
statuses["hit_nothing"] = status { $0.hit = nil }
statuses["hit_area_itself"] = status { $0.hit = 10 }
statuses["hit_path_unreadable"] = status { $0.unreadableParent = [13] }
statuses["late_before_area"] = status { $0.lateAt = 1 }
statuses["late_during_path"] = status { $0.lateAt = 3 }
statuses["late_at_hit"] = status { world in
    let probe = World(); _ = probe.observe(); world.lateAt = probe.hitReadAt
}
statuses["stop_during_bar"] = status { world in
    let probe = World(); _ = probe.observe(); world.stopAt = probe.barReadAt
}
statuses["stop_at_last_read"] = status { world in
    let probe = World(); _ = probe.observe(); world.stopAt = probe.reads
}
// A bar that says settable but disabled (content that fits): never used.
statuses["bar_disabled"] = status { $0.enabled[11] = false }
statuses["bar_enabled_unreadable"] = status { $0.enabled[11] = nil }
statuses["bar_disabled_bad_value"] = status { $0.enabled[11] = false; $0.value[11] = NSNumber(value: Double.nan) }
statuses["horizontal_disabled_only"] = status { $0.enabled[12] = false; $0.enabled[12] = nil }
// The target app's own bounded hit, asked before the whole screen.
statuses["app_hit_missing"] = status { $0.withoutAppHit = true }
statuses["app_hit_nothing"] = status { $0.appHit = nil }
statuses["app_hit_late"] = status { $0.appHitLate = true }
statuses["app_hit_other_owner"] = status { $0.owners[50] = 7; $0.appHit = 50 }
statuses["app_hit_sibling"] = status { $0.role[40] = "AXGroup"; $0.parent[40] = 1; $0.appHit = 40 }
statuses["app_hit_path_unreadable"] = status { $0.role[45] = "AXGroup"; $0.parent[45] = 10; $0.appHit = 45
    $0.unreadableParent = [45] }
put("statuses", statuses)

// Which hits were asked: the whole-screen one only after the app's own showed the area.
do {
    func counted(_ change: (World) -> Void) -> [String: Any] {
        let world = World(); change(world)
        let read = world.observe()
        return ["status": read.status.rawValue, "app_hits": world.appHits, "system_hits": world.hits]
    }
    put("hit_order", [
        "base": counted { _ in },
        "app_missing": counted { $0.withoutAppHit = true },
        "app_nothing": counted { $0.appHit = nil },
        "app_late": counted { $0.appHitLate = true },
        "app_other_owner": counted { $0.owners[50] = 7; $0.appHit = 50 },
        "app_sibling": counted { $0.role[40] = "AXGroup"; $0.parent[40] = 1; $0.appHit = 40 },
        "app_shown_system_other": counted { $0.owners[50] = 7; $0.hit = 50 },
        "disabled": counted { $0.enabled[11] = false }])
    // The window server's list over the centre square: after the app's own
    // hit showed the area, before the whole-screen hit, with the same verdict
    // the act's guard uses. The area's centre is (400, 350), its square
    // (376, 326, 48, 48).
    let pinnedRow = coverRow(coverWindow, pid: pid, windowFrame)
    func covered(_ change: (World) -> Void, examine: Bool = false) -> [String: Any] {
        let world = World(); change(world)
        let read = examine ? world.examine() : world.observe()
        var out: [String: Any] = ["status": read.status.rawValue, "app_hits": world.appHits,
                                  "windows": world.windowsCalls, "system_hits": world.hits]
        if let area = world.windowsArea { out["area"] = HaejoLive.rect(area) }
        return out
    }
    func above(_ rows: [[String: Any]]) -> (World) -> Void { { $0.rows = rows + [pinnedRow] } }
    let overCentre = CGRect(x: 300, y: 250, width: 200, height: 200)
    put("windows_order", [
        "uncovered": covered { _ in },
        "above_click": covered(above([coverRow(500, pid: 7, overCentre)])),
        "above_click_recheck": covered(above([coverRow(500, pid: 7, overCentre)]), examine: true),
        "sliver_over_square_not_centre": covered(above([coverRow(501, pid: 7, CGRect(x: 377, y: 0, width: 1, height: 600))])),
        "touching_square_edge": covered(above([coverRow(502, pid: 7, CGRect(x: 424, y: 0, width: 100, height: 600))])),
        "elsewhere": covered(above([coverRow(503, pid: 7, CGRect(x: 0, y: 0, width: 100, height: 50))])),
        "two_windows_one_over": covered(above([coverRow(503, pid: 7, CGRect(x: 0, y: 0, width: 100, height: 50)),
                                               coverRow(504, pid: 8, overCentre, layer: 3)])),
        "two_windows_clear": covered(above([coverRow(503, pid: 7, CGRect(x: 0, y: 0, width: 100, height: 50)),
                                            coverRow(505, pid: 8, CGRect(x: 700, y: 500, width: 100, height: 100))])),
        "haejo_panel_over": covered(above([coverRow(506, pid: 999, overCentre, layer: 3)])),
        "same_app_window_over": covered(above([coverRow(507, pid: pid, overCentre)])),
        "behind_pinned": covered { $0.rows = [pinnedRow, coverRow(508, pid: 7, overCentre)] },
        "no_list": covered { $0.rows = nil },
        "pinned_missing": covered { $0.rows = [coverRow(509, pid: 7, overCentre)] },
        "pinned_other_owner": covered { $0.rows = [coverRow(coverWindow, pid: 7, windowFrame)] },
        "late": covered { $0.windowsLate = true },
        "stop_at_list": covered { world in
            let probe = World(); _ = probe.observe(); world.stopAt = probe.windowsReadAt
        },
        "stop_before_list": covered { world in
            let probe = World(); _ = probe.observe(); world.stopAt = probe.windowsReadAt - 1
        },
        "late_before_list": covered { world in
            let probe = World(); _ = probe.observe(); world.lateAt = probe.windowsReadAt - 1
        },
        "app_nothing": covered { $0.appHit = nil },
        "synthetic_without_list": covered { $0.withoutWindows = true }])
    func named(_ raw: Any?) -> String {
        guard let value = HaejoLiveScroll.boolean(raw) else { return "nil" }
        return value ? "true" : "false"
    }
    var booleans: [String: String] = [:]
    booleans["true"] = named(kCFBooleanTrue)
    booleans["false"] = named(kCFBooleanFalse)
    booleans["one"] = named(NSNumber(value: 1))
    booleans["string"] = named("true")
    booleans["nil"] = named(nil)
    put("booleans", booleans)
    func back(_ parent: Bool, _ enabled: Bool?) -> Int {
        HaejoLiveScroll.readBackPosition(parentIsArea: parent, value: NSNumber(value: 0.52), enabled: enabled) ?? -1
    }
    put("read_back", ["enabled": back(true, true), "disabled": back(true, false), "enabled_unread": back(true, nil),
                      "other_parent": back(false, true)])
}

// "hit_owner_unknown": an element nobody owns answered.
do {
    let world = World(); world.hit = 60; world.role[60] = "AXGroup"
    let reader = world.reader
    var owned = reader
    owned.owner = { $0 == 60 ? nil : pid }
    put("hit_unowned", world.observe(reader: owned).status.rawValue)
}

// A ready read: what it carries, and nothing read once the walk was cut short.
do {
    let world = World()
    let read = world.observe()
    put("ready_facts", [
        "index": read.facts?.index ?? -1, "position": read.facts?.position ?? -1, "bar": read.bar ?? -1,
        "page": read.facts?.page ?? "", "area_frame": HaejoLive.rect(read.facts?.areaFrame),
        "hits": world.hits])
    let cut = World()
    cut.areas = nil
    _ = cut.observe()
    let back = World()
    _ = back.observe(foreground: false)
    put("reads_when_cut_short", ["incomplete": cut.reads, "not_front": back.reads, "incomplete_lookups": cut.nodeCalls,
                                 "not_front_lookups": back.nodeCalls])
    let none = World(); none.areas = []
    _ = none.observe()
    let two = World(); twoAreas(two, inner: CGRect(x: 0, y: 0, width: 800, height: 300),
                                outer: CGRect(x: 0, y: 300, width: 800, height: 300))
    _ = two.observe()
    put("reads_without_one_main", ["none": none.reads, "ambiguous": two.reads, "ambiguous_hits": two.hits])
}

// MARK: - Pure pieces

do {
    func pos(_ raw: CFTypeRef?) -> Int { HaejoLiveScroll.position(raw) ?? -1 }
    put("positions", [pos(NSNumber(value: 0.0)), pos(NSNumber(value: 1.0)), pos(NSNumber(value: 0.4204)),
                      pos(NSNumber(value: 0.4205)), pos(NSNumber(value: 0.9996)), pos(NSNumber(value: 1)),
                      pos(kCFBooleanFalse), pos(NSNumber(value: Double.nan)), pos(nil)])
    var legal: [String: Bool] = [:]
    for (from, to) in [(420, 520), (420, 320), (950, 1000), (50, 0), (420, 0), (420, 1000), (0, 1000), (1000, 0),
                       (420, 420), (0, 0), (1000, 1000), (420, 600), (420, 421), (420, 220), (950, 1050),
                       (50, -50), (-1, 0), (1001, 1000), (900, 1000), (100, 0)] {
        legal["\(from)>\(to)"] = HaejoLiveScroll.legal(from: from, to: to)
    }
    put("legal", legal)
    put("verified", [
        "exact": HaejoLiveScroll.verified(from: 420, to: 520, after: 520),
        "within": HaejoLiveScroll.verified(from: 420, to: 520, after: 510),
        "edge_above": HaejoLiveScroll.verified(from: 420, to: 520, after: 530),
        "outside": HaejoLiveScroll.verified(from: 420, to: 520, after: 531),
        "unread": HaejoLiveScroll.verified(from: 420, to: 520, after: nil),
        "unchanged_near": HaejoLiveScroll.verified(from: 995, to: 1000, after: 995),
        "moved_near": HaejoLiveScroll.verified(from: 995, to: 1000, after: 1000)])
    put("flags", [
        "true": HaejoLiveScroll.flag(NSNumber(value: true)), "false": HaejoLiveScroll.flag(NSNumber(value: false)),
        "one": HaejoLiveScroll.flag(NSNumber(value: 1)), "string": HaejoLiveScroll.flag("true"),
        "nil": HaejoLiveScroll.flag(nil),
        "json_true": HaejoLiveScroll.flag((try! JSONSerialization.jsonObject(with: Data("{\"a\":true}".utf8)) as! [String: Any])["a"]),
        "json_one": HaejoLiveScroll.flag((try! JSONSerialization.jsonObject(with: Data("{\"a\":1}".utf8)) as! [String: Any])["a"])])
    // The walk's area indices: checked whole before any is looked up.
    func areaCheck(_ areas: [Int]?, count: Int, nodes: [Int]? = nil) -> [String: Any] {
        let world = World()
        world.areas = areas; world.count = count
        if let nodes { world.nodes = nodes }
        let read = world.observe()
        let valid = HaejoLiveScroll.validAreas(areas, count: count).map { $0.map(String.init).joined(separator: ",") } ?? "nil"
        return ["status": read.status.rawValue, "lookups": world.nodeCalls, "reads": world.reads, "valid": valid]
    }
    let big = Array(repeating: 99, count: 100_001)
    put("area_indices", [
        "one": areaCheck([1], count: 5),
        "broad_seventeen": areaCheck([17], count: 18, nodes: Array(repeating: 99, count: 17) + [10]),
        "area_only_list": areaCheck([0], count: 1, nodes: [10]),
        "empty": areaCheck([], count: 5),
        "empty_list": areaCheck([], count: 0, nodes: []),
        "nil": areaCheck(nil, count: 5),
        "duplicate": areaCheck([1, 1], count: 5),
        "descending": areaCheck([3, 1], count: 5),
        "negative": areaCheck([-1], count: 5),
        "at_count": areaCheck([5], count: 5),
        "past_count": areaCheck([1, 9], count: 5),
        "count_negative": areaCheck([], count: -1),
        "count_short": areaCheck([1], count: 1),
        "more_areas_than_count": areaCheck([0, 1, 2], count: 2),
        "count_past_wire": areaCheck([], count: 100_001, nodes: big),
        "index_past_wire": areaCheck([100_000], count: 100_001, nodes: big),
        "count_wire_edge": areaCheck([], count: 100_000, nodes: big),
        "max_int": areaCheck([Int.max], count: 5),
        "count_max_int": areaCheck([1], count: Int.max)])
    put("settle", [
        "ready": HaejoLiveScroll.settle(.ready, sameWalk: true, foreground: true, inTime: true).rawValue,
        "changed_walk": HaejoLiveScroll.settle(.ready, sameWalk: false, foreground: true, inTime: true).rawValue,
        "late": HaejoLiveScroll.settle(.ready, sameWalk: true, foreground: true, inTime: false).rawValue,
        "left_front": HaejoLiveScroll.settle(.ready, sameWalk: true, foreground: false, inTime: true).rawValue,
        "none_left_front": HaejoLiveScroll.settle(.none, sameWalk: true, foreground: false, inTime: true).rawValue,
        "incomplete_left_front": HaejoLiveScroll.settle(.incomplete, sameWalk: true, foreground: false, inTime: true).rawValue,
        "covered": HaejoLiveScroll.settle(.covered, sameWalk: true, foreground: true, inTime: true).rawValue])
    put("projection", [
        "down": HaejoLiveScroll.isOrdinaryProjection(HaejoLiveScroll.ordinary(index: 17, from: 420, to: 520)),
        "up": HaejoLiveScroll.isOrdinaryProjection(HaejoLiveScroll.ordinary(index: 17, from: 420, to: 0)),
        "pages": HaejoLiveScroll.isOrdinaryProjection(["name": "scroll", "element_index": 17, "direction": "down", "pages": 1]),
        "left": HaejoLiveScroll.isOrdinaryProjection(["name": "scroll", "element_index": 17, "direction": "left"]),
        "set_value": HaejoLiveScroll.isOrdinaryProjection(["name": "set_value", "element_index": 17, "direction": "down"]),
        "vertical_name": HaejoLiveScroll.isOrdinaryProjection(["name": "scroll_vertical", "element_index": 17, "direction": "down"]),
        "bool_index": HaejoLiveScroll.isOrdinaryProjection(["name": "scroll", "element_index": true, "direction": "down"])])
    put("ordinary_direction", [HaejoLiveScroll.ordinary(index: 1, from: 420, to: 520)["direction"] as! String,
                               HaejoLiveScroll.ordinary(index: 1, from: 420, to: 0)["direction"] as! String])
}

// MARK: - Binding and wire

let scope = HaejoLiveScope(bundle: "com.apple.Safari", pid: pid, start: 1234.5, windowID: 4411, windowFrame: windowFrame,
                           frontPID: pid, onScreen: true, windowFront: true)
let baseFacts = World().observe().facts!
do {
    let base = HaejoLiveScroll.binding(epoch: E, scope: scope, facts: baseFacts)
    var changed: [String: Bool] = [:]
    func differs(_ name: String, _ change: (inout HaejoLiveScroll.Facts) -> Void) {
        var facts = baseFacts; change(&facts)
        changed[name] = HaejoLiveScroll.binding(epoch: E, scope: scope, facts: facts) != base
    }
    differs("index") { $0.index += 1 }
    differs("area_frame") { $0.areaFrame.origin.y += 1 }
    differs("area_identity") { $0.areaIdentity += 1 }
    differs("bar_frame") { $0.barFrame.size.height -= 1 }
    differs("bar_identity") { $0.barIdentity += 1 }
    differs("position") { $0.position += 1 }
    differs("page") { $0.page = "http://127.0.0.1:9123/long#x" }
    differs("page_to_native") { $0.page = nil }
    var moved = scope; moved.windowFrame.origin.x += 1
    changed["window_frame"] = HaejoLiveScroll.binding(epoch: E, scope: moved, facts: baseFacts) != base
    var other = scope; other.windowID += 1
    changed["window_id"] = HaejoLiveScroll.binding(epoch: E, scope: other, facts: baseFacts) != base
    changed["epoch"] = HaejoLiveScroll.binding(epoch: String(repeating: "cd", count: 16), scope: scope, facts: baseFacts) != base
    var front = scope; front.frontPID = 9
    changed["front_not_hashed"] = HaejoLiveScroll.binding(epoch: E, scope: front, facts: baseFacts) != base
    changed["stable"] = HaejoLiveScroll.binding(epoch: E, scope: scope, facts: baseFacts) != base
    put("binding_changes", changed)
    put("binding_is_hex64", HaejoLive.binding(base) != nil)
    // The same parts under another kind never hash alike.
    put("kind_separated", HaejoLiveBinding.hash(epoch: E, scope: scope, kind: .amount, parts: ["1"])
        != HaejoLiveBinding.hash(epoch: E, scope: scope, kind: .scroll, parts: ["1"]))
}

func wireJSON(_ snapshot: HaejoLiveSnapshot) -> Any {
    let reply = snapshot.reply(target: "com.apple.Safari")
    let data = try! JSONSerialization.data(withJSONObject: reply, options: [.sortedKeys])
    return try! JSONSerialization.jsonObject(with: data)
}
do {
    var ready = HaejoLiveScroll.snapshot(epoch: E, obsID: "s1", scope: scope, status: .ready, facts: baseFacts)
    ready.pointer = CGPoint(x: 10, y: 10)
    put("wire_ready", wireJSON(ready))
    put("snapshot_ready", ["complete": ready.complete, "items": ready.items.count, "item17": ready.item(1) != nil,
                           "ready": ready.scroll?.ready ?? false])
    put("wire_covered", wireJSON(HaejoLiveScroll.snapshot(epoch: E, obsID: "s1", scope: scope, status: .covered, facts: nil)))
    var big = baseFacts; big.index = 100_000
    put("wire_index_too_large", wireJSON(HaejoLiveScroll.snapshot(epoch: E, obsID: "s1", scope: scope, status: .ready, facts: big)))
    var tiny = baseFacts; tiny.areaFrame = CGRect(x: 0, y: 0, width: 0, height: 10)
    put("wire_frame_unusable", wireJSON(HaejoLiveScroll.snapshot(epoch: E, obsID: "s1", scope: scope, status: .ready, facts: tiny)))
    put("wire_ready_without_facts", wireJSON(HaejoLiveScroll.snapshot(epoch: E, obsID: "s1", scope: scope, status: .ready, facts: nil)))
    var all: [String: Any] = [:]
    for s in HaejoLiveScroll.Status.allCases where s != .ready {
        all[s.rawValue] = wireJSON(HaejoLiveScroll.snapshot(epoch: E, obsID: "s1", scope: scope, status: s, facts: baseFacts))
    }
    put("wire_statuses", all)
    // An ordinary live snapshot never has a scroll block.
    let ordinary = HaejoLiveSnapshotBuilder.build(epoch: E, obsID: "s2", scope: scope, elements: [], complete: true)
    put("ordinary_has_scroll", ordinary.scroll != nil)
    put("ordinary_wire_has_scroll", ((wireJSON(ordinary) as! [String: Any])["live"] as! [String: Any])["scroll"] != nil)
}

// MARK: - Admission

func admitted(_ msg: [String: Any], connection: HaejoLiveConnection? = nil) -> (String, [String: Any]) {
    var copy = msg
    let c = connection ?? HaejoLiveConnection(epochs: HaejoLiveEpochs())
    switch c.admit(&copy) {
    case .ordinary: return ("ordinary", copy)
    case .refused(let code): return ("refused:" + code, copy)
    case .live(let request):
        var tag = "live"
        if request.scroll { tag += ":scroll" }
        if let action = request.action { tag += ":" + "\(action)" }
        return (tag, copy)
    }
}
let observeMsg: [String: Any] = ["type": "observe", "target": "com.apple.Safari", "window_scope_id": 4411,
                                 "live_epoch": E, "live_pid": 42]
func json(_ text: String) -> Any { try! JSONSerialization.jsonObject(with: Data(text.utf8), options: [.fragmentsAllowed]) }
do {
    var admission: [String: String] = [:]
    var flagged = observeMsg; flagged["live_scroll"] = json("true")
    let (tag, passed) = admitted(flagged)
    admission["scroll_observe"] = tag
    admission["flag_stripped"] = passed["live_scroll"] == nil ? "yes" : "no"
    admission["plain_observe"] = admitted(observeMsg).0
    for (name, raw) in [("false", "false"), ("one", "1"), ("string", "\"true\""), ("null", "null"), ("list", "[true]")] {
        var msg = observeMsg; msg["live_scroll"] = json(raw)
        admission["flag_" + name] = admitted(msg).0
    }
    var ordinary: [String: Any] = ["type": "observe", "target": "com.apple.Safari", "live_scroll": json("true")]
    admission["ordinary_with_flag"] = admitted(ordinary).0
    ordinary["type"] = "ping"
    admission["ping_with_flag"] = admitted(ordinary).0
    var near = observeMsg; near["live_scrolls"] = json("true")
    admission["near_key"] = admitted(near).0

    // One connection: a scroll observation, then the act.
    func act(_ action: Any, extra: [String: Any] = [:], flag: Bool = false) -> String {
        let c = HaejoLiveConnection(epochs: HaejoLiveEpochs())
        var first = observeMsg; first["live_scroll"] = json("true")
        _ = admitted(first, connection: c)
        var msg: [String: Any] = ["type": "act", "target": "com.apple.Safari", "window_scope_id": 4411, "obs_id": "s1",
                                  "live_epoch": E, "live_pid": 42, "live_binding": String(repeating: "0", count: 64),
                                  "action": action]
        for (k, v) in extra { msg[k] = v }
        if flag { msg["live_scroll"] = json("true") }
        let first_ = admitted(msg, connection: c).0
        return first_ + " | then:" + admitted(msg, connection: c).0
    }
    admission["act_ok"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":520}"))
    admission["act_top"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":0}"))
    admission["act_extra_key"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":520,\"from\":420}"))
    admission["act_missing_to"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17}"))
    admission["act_to_high"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":1001}"))
    admission["act_to_negative"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":-1}"))
    admission["act_to_float"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":520.5}"))
    admission["act_to_bool"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":true}"))
    admission["act_to_string"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":\"520\"}"))
    admission["act_index_high"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":100000,\"to\":520}"))
    admission["act_ordinary_scroll"] = act(json("{\"name\":\"scroll\",\"element_index\":17,\"direction\":\"down\"}"))
    admission["act_click_deadline"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":520}"),
                                          extra: ["click_deadline_uptime": 5.0])
    admission["act_expect"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":520}"),
                                  extra: ["expect": ["role": "AXScrollArea"]])
    admission["act_flag"] = act(json("{\"name\":\"scroll_vertical\",\"element_index\":17,\"to\":520}"), flag: true)
    admission["set_value_still"] = act(json("{\"name\":\"set_value\",\"element_index\":3,\"value\":\"5000\"}"))
    put("admission", admission)
    let action = HaejoLiveAction.scrollVertical(index: 17, to: 520)
    put("action_names", [action.name, action.kind.rawValue, String(action.index)])
}

// MARK: - The one write

final class Log { var events: [String] = [] ; var writes: [Int] = [] ; var reads = 0 ; var waits: [Double] = [] }
func perform(_ action: HaejoLiveAction = .scrollVertical(index: 17, to: 520), from: Int = 420,
             recheck: String? = nil, halted: String? = nil, result: AXError = .success,
             readBack: Int? = 520, before: [Int?] = []) -> [String: Any] {
    let log = Log()
    let io = HaejoLiveScroll.IO(
        recheck: { log.events.append("RECHECK"); return recheck },
        halted: { log.events.append("HALTED"); return halted },
        write: { log.events.append("WRITE"); log.writes.append($0); return result },
        read: {
            log.events.append("READ"); log.reads += 1
            return log.reads <= before.count ? before[log.reads - 1] : readBack
        },
        // The bounded wait without its clock: at most five reads.
        settle: { seconds, done in
            log.waits.append(seconds)
            for _ in 0..<5 where done() { return true }
            return false
        })
    let reply = HaejoLiveScroll.perform(action, from: from, epoch: E, obsID: "s1", io: io)
    let data = try! JSONSerialization.data(withJSONObject: reply, options: [.sortedKeys])
    return ["reply": try! JSONSerialization.jsonObject(with: data), "events": log.events, "writes": log.writes,
            "reads": log.reads, "waits": log.waits]
}
do {
    var runs: [String: Any] = [:]
    runs["verified"] = perform()
    // Safari's bar still says the old value, then nothing, then the new one.
    runs["bar_lags"] = perform(before: [420, nil, 420])
    runs["within_tolerance"] = perform(readBack: 510)
    runs["outside_tolerance"] = perform(readBack: 531)
    runs["unread"] = perform(readBack: nil)
    runs["unchanged_at_end"] = perform(.scrollVertical(index: 17, to: 1000), from: 995, readBack: 995)
    runs["top"] = perform(.scrollVertical(index: 17, to: 0), readBack: 0)
    runs["recheck_refuses"] = perform(recheck: "live_target_changed")
    runs["halted"] = perform(halted: "aborted_by_user")
    runs["illegal_target"] = perform(.scrollVertical(index: 17, to: 600))
    runs["same_target"] = perform(.scrollVertical(index: 17, to: 420))
    runs["unsupported"] = perform(result: .actionUnsupported)
    runs["cannot_complete"] = perform(result: .cannotComplete)
    // The bar turns disabled (or unreadable) by the read back: never verified.
    runs["disabled_after_write"] = perform(readBack: HaejoLiveScroll.readBackPosition(
        parentIsArea: true, value: NSNumber(value: 0.52), enabled: false))
    runs["enabled_unread_after_write"] = perform(readBack: HaejoLiveScroll.readBackPosition(
        parentIsArea: true, value: NSNumber(value: 0.52), enabled: nil))
    runs["enabled_after_write"] = perform(readBack: HaejoLiveScroll.readBackPosition(
        parentIsArea: true, value: NSNumber(value: 0.52), enabled: true))
    runs["not_a_scroll"] = perform(.setAmount(index: 3, digits: "5000"))
    put("perform", runs)
    // The R2 dispatch never addresses a scroll bar.
    var writes = 0, presses = 0
    let io = HaejoLiveIO(recheck: { nil }, write: { _ in writes += 1; return .success }, read: { nil },
                         press: { presses += 1; return .success })
    let r2 = HaejoLiveDispatch.perform(.scrollVertical(index: 17, to: 520), epoch: E, obsID: "s1", io: io)
    put("r2_dispatch", ["error": r2["error"] as? String ?? "", "writes": writes, "presses": presses])
}

// MARK: - The recheck before the write, on the same made-up window

do {
    func guarded(_ change: (World) -> Void = { _ in }, stopNow: Bool = false) -> String {
        let world = World()
        let seen = world.observe()
        let binding = HaejoLiveScroll.binding(epoch: E, scope: scope, facts: seen.facts!)
        change(world)
        var bar: Int? = nil
        let guardrail = HaejoLiveGuard(
            stopped: { stopNow }, callerGone: { false }, currentEpoch: { E }, observationCurrent: { true },
            scopeCurrent: { true }, foreground: { true },
            freshBinding: {
                let read = world.examine()
                guard read.status == .ready, let facts = read.facts, facts.position == seen.facts!.position else { return nil }
                bar = read.bar
                return HaejoLiveScroll.binding(epoch: E, scope: scope, facts: facts)
            })
        let problem = guardrail.problem(epoch: E, binding: binding)
        return (problem ?? "ok") + (bar.map { ":bar\($0)" } ?? "")
    }
    put("recheck", [
        "unchanged": guarded(),
        "person_scrolled": guarded { $0.value[11] = NSNumber(value: 0.5) },
        "page_navigated": guarded { $0.pages[13] = "http://127.0.0.1:9123/next" },
        "area_moved": guarded { $0.frames[10] = CGRect(x: 0, y: 90, width: 800, height: 510) },
        "bar_replaced": guarded { world in world.kids[10] = [13, 17, 12]; world.role[17] = "AXScrollBar"
            world.parent[17] = 10; world.orientation[17] = "AXVerticalOrientation"
            world.value[17] = NSNumber(value: 0.42); world.settable.insert(17); world.frames[17] = world.frames[11]
            world.enabled[17] = true },
        "popover_now_covers": guarded { $0.role[40] = "AXPopover"; $0.parent[40] = 1; $0.hit = 40 },
        "bar_disabled_before_write": guarded { $0.enabled[11] = false },
        "bar_enabled_unread_before_write": guarded { $0.enabled[11] = nil },
        "app_hit_busy_before_write": guarded { $0.appHitLate = true },
        "app_hit_gone_before_write": guarded { $0.appHit = nil },
        "panel_now_covers": guarded { $0.owners[50] = 7; $0.hit = 50 },
        "stopped": guarded(stopNow: true)])
}

// MARK: - The serve seam (seam.swift, generated by the test from the real sources)
//
// `serveOne` is serve's own admission switch and encoding, `FakeSession.respond`
// ends with ParallelSession.respond's own timing lines, and `withAbortSource`
// is the helper's; only `handle` is scripted here.

do {
    func decoded(_ data: Data?) -> Any {
        guard let data, data.last == 0x0A,
              let object = try? JSONSerialization.jsonObject(with: data.dropLast()) else { return "unencoded" }
        return object
    }
    let seamObserve: [String: Any] = ["type": "observe", "target": "com.apple.Safari", "window_scope_id": 4411,
                                      "live_epoch": E, "live_pid": 42]
    func seamAct(_ action: [String: Any]) -> [String: Any] {
        ["type": "act", "target": "com.apple.Safari", "window_scope_id": 4411, "obs_id": "s1", "live_epoch": E,
         "live_pid": 42, "live_binding": String(repeating: "0", count: 64), "action": action]
    }
    let scrollAction: [String: Any] = ["name": "scroll_vertical", "element_index": 1, "to": 520]
    let observation: [String: Any] = ["type": "observation", "obs_id": "s1", "target": "com.apple.Safari",
                                      "live": ["epoch": E, "scroll": ["status": "none"]]]
    func liveBlock(_ outcome: String) -> [String: Any] { ["epoch": E, "outcome": outcome, "kind": "scroll"] }
    let verifiedReply: [String: Any] = ["type": "acted", "action": "scroll_vertical", "obs_id": "s1",
                                        "unverified": false, "live": liveBlock("verified")]
    var unverifiedReply = verifiedReply
    unverifiedReply["unverified"] = true; unverifiedReply["live"] = liveBlock("dispatched")

    /// One connection: an observation (live, scroll-flagged or ordinary), then
    /// an act, each answered by `handle` after `delay` seconds (bounded sleeps).
    func run(flag: Bool = true, live: Bool = true, observeDelay: Double = 0, act: [String: Any]?,
             reply: [String: Any], delay: Double) -> [String: Any] {
        let connection = HaejoLiveConnection(epochs: HaejoLiveEpochs())
        let session = FakeSession()
        var routes: [String] = []
        func answer(_ scripted: [String: Any], after seconds: Double) -> ([String: Any]) -> [String: Any] {
            { msg in
                let (route, _) = HaejoLiveContext.route(msg, inFlight: HaejoLiveInFlight.shared.current)
                routes.append(route == .live ? "live" : route == .ordinary ? "ordinary" : "refused")
                if seconds > 0 { Thread.sleep(forTimeInterval: seconds) }
                return scripted
            }
        }
        var out: [String: Any] = [:]
        if live {
            var first = seamObserve
            if flag { first["live_scroll"] = true }
            session.handler = answer(observation, after: observeDelay)
            out["observe"] = decoded(serveOne(first, live: connection, session: session, fd: -1))
        }
        if let act {
            var msg = live ? seamAct(act) : ["type": "act", "target": "com.apple.Safari", "obs_id": "s1", "action": act]
            if !live { msg.removeValue(forKey: "live_epoch") }
            session.handler = answer(reply, after: delay)
            out["act"] = decoded(serveOne(msg, live: connection, session: session, fd: -1))
        }
        out["routes"] = routes
        return out
    }
    let slow = 0.03
    var seam: [String: Any] = [:]
    seam["scroll_verified_slow"] = run(act: scrollAction, reply: verifiedReply, delay: slow)
    seam["scroll_unverified_slow"] = run(act: scrollAction, reply: unverifiedReply, delay: slow)
    seam["scroll_verified_fast"] = run(act: scrollAction, reply: verifiedReply, delay: 0)
    var extra = verifiedReply; extra["extra"] = 1
    seam["scroll_extra_slow"] = run(act: scrollAction, reply: extra, delay: slow)
    var nested = verifiedReply
    nested["live"] = ["epoch": E, "outcome": "verified", "kind": "scroll", "coordination_elapsed_ms": 5]
    seam["scroll_nested_slow"] = run(act: scrollAction, reply: nested, delay: slow)
    seam["scroll_error_slow"] = run(act: scrollAction, reply: ["type": "error", "error": "aborted_by_user",
                                                               "effect": "not_started", "live": liveBlock("not_started")],
                                    delay: slow)
    seam["scroll_observe_slow"] = run(observeDelay: slow, act: nil, reply: [:], delay: 0)
    seam["amount_slow"] = run(flag: false, act: ["name": "set_value", "element_index": 3, "value": "5000"],
                              reply: ["type": "acted", "action": "set_value", "obs_id": "s1", "unverified": false,
                                      "live": ["epoch": E, "outcome": "verified", "kind": "set_amount"]], delay: slow)
    seam["ordinary_slow"] = run(live: false, act: ["name": "scroll", "element_index": 1, "direction": "down"],
                                reply: ["type": "acted", "action": "scroll", "obs_id": "s1"], delay: slow)
    // Refused at admission: never reaches the session.
    seam["refused"] = run(flag: true, act: ["name": "scroll_vertical", "element_index": 1, "to": 520, "x": 1],
                          reply: verifiedReply, delay: slow)
    put("seam", seam)
    // The pure seam itself, keyed on the typed request only.
    let scrollRequest = HaejoLiveRequest(epoch: E, pid: 42, target: "t", binding: nil,
                                         action: .scrollVertical(index: 1, to: 520))
    let amountRequest = HaejoLiveRequest(epoch: E, pid: 42, target: "t", binding: nil,
                                         action: .setAmount(index: 1, digits: "5"))
    var observeRequest = HaejoLiveRequest(epoch: E, pid: 42, target: "t", binding: nil, action: nil)
    observeRequest.scroll = true
    let timed: [String: Any] = ["type": "acted", "coordination_elapsed_ms": 40, "other": 1]
    put("wire_reply", [
        "scroll": HaejoLiveScroll.wireReply(timed, request: scrollRequest).keys.sorted(),
        "amount": HaejoLiveScroll.wireReply(timed, request: amountRequest).keys.sorted(),
        "observe": HaejoLiveScroll.wireReply(timed, request: observeRequest).keys.sorted()])
}

let data = try! JSONSerialization.data(withJSONObject: results, options: [.sortedKeys])
FileHandle.standardOutput.write(data)
