// Compiled with the REAL helper/LiveDirective.swift in a temporary directory by
// tests/test_live_virtual.py. A made-up virtual list: a scrolling box of 40 pt
// rows recycled from a fixed pool of row nodes, so the order the tree lists
// the amount fields in rotates against their order on screen and the visible
// rows can sit past the candidate detail budget. The production
// HaejoLiveAncestry.context, HaejoLiveOcclusion.observe and
// HaejoLiveSnapshotBuilder.build run on it. No AX, app, screen or input.
//
// stdout {"<scenario>": {"complete", "wire", "verdicts", "recalled", "asked", "hits"}}

import Foundation
import CoreGraphics

let PID: Int32 = 4242
let E = "0123456789abcdef0123456789abcdef"
let PAGE = "http://127.0.0.1:8765/expense"
let WINDOW = CGRect(x: 0, y: 0, width: 800, height: 600)
let VIEW = CGRect(x: 0, y: 100, width: 800, height: 500)
let BOXRECT = CGRect(x: 20, y: 140, width: 420, height: 400)
let APP = 0, WIN = 1, PAGE_SCROLL = 11, WEB = 12, BOX = 13, NESTED = 14

struct Options {
    var pool = 30
    var scrollTop: CGFloat = 815
    var boxIsScrollArea = true
    var boxFrameReadable = true
    var hitCost = 0.001
    var stopAtHit: Int? = nil
    var labels: [Int: String] = [:]          // row number -> label instead of "항목 n 금액"
    var cover: CGRect? = nil                 // an overlay in front of everything
    var nestedRow: Int? = nil                // this row's field sits in a nested web area
    var forgedRow: Int? = nil                // this row's field arrives claiming recall evidence
    var secureRow: Int? = nil                // this row's field is a secure text field
}

final class World {
    var parent: [Int: Int] = [APP: -1, WIN: APP, PAGE_SCROLL: WIN, WEB: PAGE_SCROLL]
    var role: [Int: String] = [APP: "AXApplication", WIN: "AXWindow", PAGE_SCROLL: "AXScrollArea", WEB: "AXWebArea"]
    var frames: [Int: CGRect] = [PAGE_SCROLL: VIEW]
    var rects: [Int: CGRect] = [:]
    var front: [Int] = []                    // hit order for elements, front first
    var clock = 100.0, hitCost = 0.001, stepCost = 0.0002
    var stopAtHit: Int? = nil, stopped = false
    var hits = 0
    var asked: [Int] = []
    var cover: CGRect? = nil
    var now: () -> Double { { self.clock } }

    var reader: HaejoLiveAncestry.Reader<Int> {
        HaejoLiveAncestry.Reader(
            step: { node, _ in
                self.clock += self.stepCost
                guard let p = self.parent[node] else { return (nil, .failed) }
                return p < 0 ? (self.role[node], .top) : (self.role[node], .parent(p))
            },
            isWindow: { $0 == WIN }, same: { $0 == $1 },
            identity: { $0 == WEB ? 99 : ($0 == NESTED ? 98 : $0 + 1000) },
            page: { node, _ in self.clock += self.stepCost; return node == WEB || node == NESTED ? PAGE : nil },
            frame: { node, _ in self.clock += self.stepCost; return self.frames[node] })
    }
    var probe: HaejoLiveHit.Probe<Int> {
        HaejoLiveHit.Probe(
            hit: { point, _ in
                self.hits += 1; self.clock += self.hitCost
                if let at = self.stopAtHit, self.hits >= at { self.stopped = true }
                if let cover = self.cover, cover.contains(point) { return 50 }
                // Row content shows only inside the box; the box clips it.
                if BOXRECT.contains(point), let node = self.front.first(where: { self.rects[$0]!.contains(point) }) { return node }
                if BOXRECT.contains(point) { return BOX }
                if VIEW.contains(point) { return WEB }
                return WIN
            },
            owner: { _ in PID },
            reader: reader.memoized())
    }
}

let scope = HaejoLiveScope(bundle: "com.apple.Safari", pid: PID, start: 1234.5, windowID: 77, windowFrame: WINDOW,
                           frontPID: PID, onScreen: true, windowFront: true)

func scenario(_ o: Options) -> [String: Any] {
    let w = World()
    w.hitCost = o.hitCost; w.stopAtHit = o.stopAtHit; w.cover = o.cover
    w.parent[BOX] = WEB; w.role[BOX] = o.boxIsScrollArea ? "AXScrollArea" : "AXGroup"
    if o.boxIsScrollArea && o.boxFrameReadable { w.frames[BOX] = BOXRECT }
    w.parent[NESTED] = BOX; w.role[NESTED] = "AXWebArea"
    w.parent[50] = WEB; w.role[50] = "AXGroup"
    // As the page renders: rows first..first+pool-1, row n in pool slot n % pool.
    let first = max(0, Int(o.scrollTop / 40) - 5)
    var rowOf: [Int: Int] = [:]
    for n in first..<(first + o.pool) { rowOf[n % o.pool] = n }
    var elements: [(index: Int, facts: HaejoLiveFacts)] = []
    var candidates = 0
    for k in 0..<o.pool {
        let n = rowOf[k]!
        let top = BOXRECT.minY + CGFloat(n) * 40 - o.scrollTop
        let rowNode = 100 + k, field = 200 + k, button = 300 + k
        w.parent[rowNode] = BOX; w.role[rowNode] = "AXGroup"
        w.parent[field] = n == o.nestedRow ? NESTED : rowNode; w.role[field] = "AXTextField"
        w.parent[button] = rowNode; w.role[button] = "AXButton"
        w.rects[field] = CGRect(x: 120, y: top + 5, width: 150, height: 30)
        w.rects[button] = CGRect(x: 280, y: top + 5, width: 80, height: 30)
        w.front += [field, button]
        var f = HaejoLiveFacts()
        f.role = "AXTextField"; f.description = o.labels[n] ?? "항목 \(n) 금액"; f.identifier = "haejo-live-r\(n)-amount"
        if n == o.secureRow { f.subrole = "AXSecureTextField" }
        f.frame = w.rects[field]; f.enabled = true
        if f.candidate {
            candidates += 1
            // Only the detail budget reads a value and settability (as liveObserve).
            if candidates <= HaejoLive.maxCandidates {
                f.value = String((n * 37) % 9000 + 100); f.valueSettable = true
                HaejoLiveAncestry.context(&f, from: field, reader: w.reader, now: w.now, deadline: w.clock + 2,
                                          stopped: { w.stopped })
            }
        }
        if n == o.forgedRow { f.recallShown = true; f.hit = .shown }
        elements.append((field, f))
        var b = HaejoLiveFacts()
        b.role = "AXButton"; b.title = "제출"; b.frame = w.rects[button]; b.enabled = true
        elements.append((button, b))
    }
    let deadline = w.clock + 2
    HaejoLiveOcclusion.observe(&elements, node: { w.asked.append($0); return $0 }, window: WINDOW, pid: PID,
                               probe: w.probe, now: w.now, deadline: deadline, stopped: { w.stopped })
    let snap = HaejoLiveSnapshotBuilder.build(epoch: E, obsID: "v1", scope: scope, elements: elements,
                                              complete: !w.stopped && w.clock <= deadline)
    var verdicts: [String: String] = [:], recalled: [Int] = [], rows: [String: Int] = [:], ranks: [String: Int] = [:]
    var rank = 0
    for e in elements where e.facts.role == "AXTextField" {
        let n = rowOf[e.index - 200]!
        rows[String(e.index)] = n
        if e.facts.candidate { rank += 1; ranks[String(n)] = rank }
        switch e.facts.hit { case .shown?: verdicts[String(n)] = "shown"; case .covered?: verdicts[String(n)] = "covered"
                             case .unknown?: verdicts[String(n)] = "unknown"; case nil: verdicts[String(n)] = "none" }
        if e.facts.recallShown { recalled.append(n) }
    }
    return ["complete": snap.complete, "wire": snap.wire!, "verdicts": verdicts, "recalled": recalled.sorted(),
            "ranks": ranks, "asked": w.asked.compactMap { rows[String($0)] }, "hits": w.hits,
            "rows": snap.items.compactMap { rows[String($0.index)] }]
}

var out: [String: Any] = [:]
out["inner_initial"] = scenario(Options())
out["inner_scrolled"] = scenario(Options(scrollTop: 935))
out["group_initial"] = scenario(Options(boxIsScrollArea: false))
out["group_scrolled"] = scenario(Options(scrollTop: 935, boxIsScrollArea: false))
out["box_frame_unreadable"] = scenario(Options(boxFrameReadable: false))
out["out_of_time"] = scenario(Options(hitCost: 0.02))
// The stop lands on the second hit of the second recalled row.
out["stopped"] = scenario(Options(stopAtHit: HaejoLiveHit.fullPoints + 2))
out["twins_both_visible"] = scenario(Options(labels: [25: "항목 25 금액", 27: "항목 25 금액"]))
out["twin_hidden"] = scenario(Options(labels: [40: "항목 25 금액"]))
out["past_the_cap"] = scenario(Options(pool: 50, scrollTop: 1415))
out["covered_row"] = scenario(Options(cover: CGRect(x: 100, y: 285, width: 200, height: 20)))
out["forged_on_covered_row"] = scenario(Options(cover: CGRect(x: 100, y: 285, width: 200, height: 20), forgedRow: 24))
out["nested_frame_row"] = scenario(Options(nestedRow: 26))
out["secure_row"] = scenario(Options(secureRow: 23))
out["short_list"] = scenario(Options(pool: 10, scrollTop: 0))
print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
