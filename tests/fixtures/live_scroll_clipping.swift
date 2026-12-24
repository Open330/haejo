// Test-only: HaejoLiveScroll's inner clipping check (helper/LiveDirective.swift)
// fed made-up elements shaped like the frames measured on real Safari QA
// pages. Compiled together with the REAL LiveDirective.swift; no AX tree,
// app, screen, pointer or input is touched. Prints one JSON object;
// tests/test_live_scroll_clipping.py judges it.

import ApplicationServices
import CoreGraphics
import Foundation

var results: [String: Any] = [:]
func put(_ name: String, _ value: Any) { results[name] = value }

let pid: Int32 = 42
let windowFrame = CGRect(x: 390, y: 100, width: 1030, height: 710)
let coverWindow: UInt32 = 77
func coverRow(_ number: UInt32, pid: Int32, _ bounds: CGRect) -> [String: Any] {
    [kCGWindowNumber as String: NSNumber(value: number), kCGWindowOwnerPID as String: NSNumber(value: pid),
     kCGWindowLayer as String: NSNumber(value: 0), kCGWindowAlpha as String: NSNumber(value: 1.0),
     kCGWindowBounds as String: bounds.dictionaryRepresentation as NSDictionary,
     kCGWindowIsOnscreen as String: kCFBooleanTrue as Any]
}

let areaFrame = CGRect(x: 399, y: 147, width: 1015, height: 651)
let childYs: [CGFloat] = [244, 593, 942, 1292, 1641]

/// Node ids: 0 application, 1 window, 10 the page's scroll area, 11 its
/// vertical bar, 13 its web area, 20 main, 21 the group around the hit,
/// 30...34 the group's children, 40 the hit (text in a child).
final class World {
    var role: [Int: String] = [0: "AXApplication", 1: "AXWindow", 10: "AXScrollArea", 11: "AXScrollBar",
                               13: "AXWebArea", 20: "AXGroup", 21: "AXGroup", 40: "AXStaticText"]
    var parent: [Int: Int] = [1: 0, 10: 1, 11: 10, 13: 10, 20: 13, 21: 20, 40: 30]
    var frames: [Int: CGRect] = [10: areaFrame, 11: CGRect(x: 1399, y: 147, width: 15, height: 651)]
    var kids: [Int: [Int]?] = [10: [13, 11], 20: [21], 21: [30, 31, 32, 33, 34]]
    var owners: [Int: Int32] = [:]
    var unreadableParent: Set<Int> = []
    var missingFrame: Set<Int> = []
    var hit = 40
    var withoutClipFrame = false
    var t = 100.0
    var reads = 0
    var lateAt = Int.max
    var stopAt = Int.max
    var clipReads = 0
    var firstClipAt = 0
    var screenHits = 0
    var windowsCalls = 0

    /// The normal Safari page, the outer page scrolled down by `offset`.
    init(normal offset: CGFloat = 0) {
        frames[13] = CGRect(x: 399, y: 147 - offset, width: 1015, height: 1934)
        frames[20] = CGRect(x: 604, y: 147 - offset, width: 605, height: 1935)
        frames[21] = CGRect(x: 616, y: 244 - offset, width: 581, height: 1748)
        for (i, y) in childYs.enumerated() {
            role[30 + i] = "AXGroup"; parent[30 + i] = 21; kids[30 + i] = [Int]()
            frames[30 + i] = CGRect(x: 616, y: y - offset, width: 581, height: 350)
        }
        placeHit()
    }

    /// The nested Safari page: an inner article scrolled down by `inner`.
    init(nested inner: CGFloat) {
        frames[13] = CGRect(x: 399, y: 147, width: 1015, height: 1332)
        frames[20] = CGRect(x: 604, y: 147, width: 605, height: 1935)
        frames[21] = CGRect(x: 411, y: 244, width: 991, height: 447)
        for (i, y) in [CGFloat(246), 595, 944, 1294, 1643].enumerated() {
            role[30 + i] = "AXGroup"; parent[30 + i] = 21; kids[30 + i] = [Int]()
            frames[30 + i] = CGRect(x: 413, y: y - inner, width: 987, height: 350)
        }
        placeHit()
    }

    /// The hit: text in whichever child holds the area's centre.
    func placeHit() {
        let centre = CGPoint(x: areaFrame.midX, y: areaFrame.midY)
        let holder = (30...34).first { frames[$0]!.contains(centre) } ?? 30
        parent[40] = holder
        kids[holder] = [40]
        frames[40] = CGRect(x: centre.x - 40, y: centre.y - 8, width: 80, height: 16)
    }

    func tick() { reads += 1; t += 0.001; if reads >= lateAt { t += 100 } }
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
            isWindow: { $0 == 1 },
            same: { $0 == $1 },
            identity: { $0 &* 7919 },
            page: { _, _ in self.tick(); return "http://127.0.0.1:9123/qa" },
            frame: { node, _ in self.tick(); return self.frames[node] })
        return HaejoLiveScroll.Reader<Int>(
            ancestry: ancestry,
            area: { node, _ in self.tick(); return (self.role[node], self.frames[node]) },
            children: { node, _ in self.tick(); return self.kids[node] ?? nil },
            bar: { node, _ in
                self.tick()
                return HaejoLiveScroll.BarRead(orientation: "AXVerticalOrientation", value: NSNumber(value: 0.0),
                                               settable: true, frame: self.frames[node], enabled: true)
            },
            owner: { self.owners[$0] ?? pid },
            hit: { _, _ in self.tick(); self.screenHits += 1; return self.hit },
            appHit: { _, _ in self.tick(); return self.hit },
            windows: { area in
                self.tick(); self.windowsCalls += 1
                return HaejoLiveCover.verdict(rows: [coverRow(coverWindow, pid: pid, windowFrame)],
                                              windowID: coverWindow, pid: pid, areas: [area])
            },
            clipFrame: withoutClipFrame ? nil : { node, _ in
                self.tick(); self.clipReads += 1
                if self.firstClipAt == 0 { self.firstClipAt = self.reads }
                return self.missingFrame.contains(node) ? nil : self.frames[node]
            })
    }

    func examine() -> HaejoLiveScroll.Read<Int> {
        let deadline = t + HaejoLive.recheckSeconds
        return HaejoLiveScroll.examine(index: 1, node: 10, window: windowFrame, pid: pid, reader: reader,
                                       now: { self.t }, deadline: deadline, stopped: { self.stopped })
    }
}

func status(_ world: World, _ change: (World) -> Void = { _ in }) -> String {
    change(world)
    return world.examine().status.rawValue
}

var statuses: [String: String] = [:]
statuses["normal"] = status(World(normal: 0))
statuses["normal_scrolled_500"] = status(World(normal: 500))
statuses["normal_scrolled_1200"] = status(World(normal: 1200))
statuses["nested"] = status(World(nested: 0))
statuses["nested_inner_scrolled_300"] = status(World(nested: 300))
statuses["nested_inner_scrolled_bottom"] = status(World(nested: 1643 + 350 - 691))
// The nested page with the outer page scrolled a little: everything moves together.
statuses["nested_outer_scrolled"] = status(World(nested: 0)) { w in
    for n in [13, 20, 21, 30, 31, 32, 33, 34] { w.frames[n] = w.frames[n]!.offsetBy(dx: 0, dy: -60) }
    w.placeHit()
}
// Rounding: every child a point past the group's bottom and top.
statuses["normal_rounding"] = status(World(normal: 0)) { w in
    w.frames[34] = CGRect(x: 616, y: 1641, width: 581, height: 353)
    w.frames[30] = CGRect(x: 616, y: 243, width: 581, height: 351)
}
statuses["normal_small_overflow"] = status(World(normal: 0)) { w in
    w.frames[34] = CGRect(x: 616, y: 1641, width: 581, height: 350 + 20)
}
// Only horizontal overflow (a wide child): not judged.
statuses["normal_wide_child"] = status(World(normal: 0)) { w in
    w.frames[31] = CGRect(x: 400, y: 593, width: 1100, height: 350)
}
// A small clipping box under the hit (a code block): not large, not judged.
statuses["small_clipped_box"] = status(World(normal: 0)) { w in
    let holder = w.parent[40]!
    w.role[50] = "AXGroup"; w.parent[50] = holder; w.kids[holder] = [50]
    w.frames[50] = CGRect(x: 800, y: 440, width: 200, height: 80)
    w.role[51] = "AXGroup"; w.parent[51] = 50; w.kids[50] = [51, 40]
    w.frames[51] = CGRect(x: 800, y: 440, width: 200, height: 600)
    w.parent[40] = 50
}
// An inner large AXScrollArea or web area on the path: nested.
statuses["inner_scroll_area"] = status(World(normal: 0)) { w in w.role[21] = "AXScrollArea" }
statuses["inner_web_area"] = status(World(normal: 0)) { w in w.role[21] = "AXWebArea" }
// A title or subrole alone is no evidence: the check never reads them, so a
// plain article group that fits is ready.
statuses["article_fits"] = status(World(normal: 0)) { w in w.role[21] = "AXGroup" }
// The hit is the area itself (not on the page): the check does not apply.
statuses["hit_on_area"] = status(World(nested: 0)) { w in w.hit = 10 }
// Native content (no web area): the check does not apply.
statuses["native"] = status(World(nested: 0)) { w in w.kids[10] = [11]; w.parent[20] = 10 }
// Synthetic readers without page geometry keep the old behaviour.
statuses["no_clip_reader_nested"] = status(World(nested: 0)) { w in w.withoutClipFrame = true }

// Uncertainty: unreadable, never ready.
statuses["chain_frame_unreadable"] = status(World(normal: 0)) { w in w.missingFrame = [21] }
statuses["child_frame_unreadable"] = status(World(normal: 0)) { w in w.missingFrame = [33] }
statuses["children_unreadable"] = status(World(normal: 0)) { w in w.kids[21] = .some(nil) }
statuses["children_too_many"] = status(World(normal: 0)) { w in
    var list: [Int] = []
    for i in 0...HaejoLiveScroll.maxChildren { list.append(1000 + i); w.frames[1000 + i] = CGRect(x: 616, y: 244, width: 1, height: 1) }
    w.kids[21] = list
}
statuses["chain_step_failed"] = status(World(normal: 0)) { w in w.unreadableParent = [21] }
statuses["chain_owner_other"] = status(World(normal: 0)) { w in w.owners[21] = 7 }
statuses["child_owner_other"] = status(World(normal: 0)) { w in w.owners[33] = 7 }
statuses["chain_cycle"] = status(World(normal: 0)) { w in w.parent[20] = 21 }
// Past the read bound: three large containers of 160 children each.
statuses["read_bound"] = status(World(normal: 0)) { w in
    for container in [20, 21, w.parent[40]!] {
        var list: [Int] = []
        for i in 0..<HaejoLiveScroll.maxChildren {
            let n = 2000 + container * 1000 + i
            list.append(n); w.frames[n] = CGRect(x: 616, y: 300, width: 10, height: 10)
        }
        w.kids[container] = list
    }
}
// Within the read bound: one large container of 160 fitting children.
statuses["many_children_fit"] = status(World(normal: 0)) { w in
    var list: [Int] = []
    for i in 0..<HaejoLiveScroll.maxChildren {
        list.append(5000 + i); w.frames[5000 + i] = CGRect(x: 616, y: 300 + CGFloat(i), width: 10, height: 10)
    }
    w.kids[21] = list
}

// Time and stops inside the check: incomplete.
let probe = World(nested: 0)
_ = probe.examine()
let firstClip = probe.firstClipAt
put("first_clip_at", firstClip)
statuses["late_in_check"] = status(World(normal: 0)) { w in w.lateAt = firstClip }
statuses["stopped_in_check"] = status(World(normal: 0)) { w in w.stopAt = firstClip }
statuses["late_in_check_nested"] = status(World(nested: 0)) { w in w.lateAt = firstClip + 2 }
put("statuses", statuses)

// Order: a refused nested page never reaches the window list or the whole-screen hit.
let nested = World(nested: 0)
_ = nested.examine()
put("nested_screen_hits", nested.screenHits)
put("nested_windows_calls", nested.windowsCalls)
let normal = World(normal: 0)
let ready = normal.examine()
put("normal_screen_hits", normal.screenHits)
put("normal_windows_calls", normal.windowsCalls)
put("normal_clip_reads", normal.clipReads)
put("normal_has_facts", ready.facts != nil && ready.bar == 11)
// Fresh reads: a second examine of the same world reads every frame again.
_ = normal.examine()
put("normal_clip_reads_twice", normal.clipReads)

// The pure policy on the measured frames.
let normalGroup = CGRect(x: 616, y: 244, width: 581, height: 1748)
let nestedGroup = CGRect(x: 411, y: 244, width: 991, height: 447)
put("pure_normal", HaejoLiveScroll.clipped(container: normalGroup,
    children: childYs.map { CGRect(x: 616, y: $0, width: 581, height: 350) }, area: areaFrame))
put("pure_nested", HaejoLiveScroll.clipped(container: nestedGroup,
    children: [246, 595, 944, 1294, 1643].map { CGRect(x: 413, y: $0, width: 987, height: 350) }, area: areaFrame))
put("pure_nested_up", HaejoLiveScroll.clipped(container: nestedGroup,
    children: [CGRect(x: 413, y: -200, width: 987, height: 350)], area: areaFrame))
put("pure_zero_height_ignored", HaejoLiveScroll.clipped(container: nestedGroup,
    children: [CGRect(x: 413, y: 2000, width: 987, height: 0)], area: areaFrame))
put("pure_small_container", HaejoLiveScroll.clipped(container: CGRect(x: 800, y: 440, width: 200, height: 80),
    children: [CGRect(x: 800, y: 440, width: 200, height: 600)], area: areaFrame))
put("pure_slack_edge", HaejoLiveScroll.clipped(container: nestedGroup,
    children: [CGRect(x: 413, y: 246, width: 987, height: 447 - 2 + 44)], area: areaFrame))
put("pure_slack_past", HaejoLiveScroll.clipped(container: nestedGroup,
    children: [CGRect(x: 413, y: 246, width: 987, height: 447 - 2 + 46)], area: areaFrame))

let data = try! JSONSerialization.data(withJSONObject: results, options: [.sortedKeys])
print(String(data: data, encoding: .utf8)!)
