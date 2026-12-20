// Compiled with the REAL helper/LiveDirective.swift in a temporary directory by
// tests/test_live_occlusion.py. A made-up app (integer nodes, parents, roles,
// scroll-area frames and a front-to-back stack of hit rectangles) answers the
// production HaejoLiveHit / HaejoLiveOcclusion / HaejoLiveSnapshotBuilder /
// HaejoLiveGuard / HaejoLiveDispatch code. No AX, app, screen or input.
//
// stdout {"points": …, "judge": …, "observe": …, "recheck": …}

import Foundation
import CoreGraphics
import ApplicationServices

let PID: Int32 = 4242
let E = "0123456789abcdef0123456789abcdef"
let PAGE = "http://127.0.0.1:8765/expense"
let WINDOW = CGRect(x: 0, y: 0, width: 800, height: 600)
let VIEW = CGRect(x: 0, y: 100, width: 800, height: 500)
let APP = 0, WIN = 1, OTHER_WINDOW = 2, TOOLBAR = 10, PAGE_SCROLL = 11, WEB = 12

let FULL = HaejoLiveHit.fullPoints

/// `point` lies strictly inside `rect` with its corners rounded by `radius`.
func insideRounded(_ point: CGPoint, _ rect: CGRect, _ radius: CGFloat) -> Bool {
    let r = min(radius, rect.width / 2, rect.height / 2)
    guard r > 0 else { return true }   // a plain rectangle: CGRect.contains alone decides
    guard point.x > rect.minX, point.x < rect.maxX, point.y > rect.minY, point.y < rect.maxY else { return false }
    let cx = min(max(point.x, rect.minX + r), rect.maxX - r), cy = min(max(point.y, rect.minY + r), rect.maxY - r)
    let dx = point.x - cx, dy = point.y - cy
    return dx * dx + dy * dy < r * r
}

struct Spec {
    var id: Int
    var role: String
    var label: String
    var identifier: String
    var frame: CGRect
    var value: String? = nil
    var subrole = ""
}

final class World {
    var parent: [Int: Int] = [APP: -1, WIN: APP, OTHER_WINDOW: APP, TOOLBAR: WIN, PAGE_SCROLL: WIN, WEB: PAGE_SCROLL]
    var role: [Int: String] = [APP: "AXApplication", WIN: "AXWindow", OTHER_WINDOW: "AXWindow", TOOLBAR: "AXToolbar",
                               PAGE_SCROLL: "AXScrollArea", WEB: "AXWebArea"]
    var frames: [Int: CGRect] = [PAGE_SCROLL: VIEW]
    var owner: [Int: Int32] = [:]
    var noOwner: Set<Int> = []
    var failParent: Set<Int> = []
    /// Front to back; the first rectangle holding the point answers.
    var front: [(node: Int, rect: CGRect)] = []
    var specs: [Spec] = []
    var clock = 100.0
    var hitCost = 0.001, stepCost = 0.0002
    var stopAtHit: Int? = nil
    var stopped = false
    var hitCount = 0, stepCount = 0
    var hitBudgets: [Float] = [], stepBudgets: [Float] = []
    var hitPoints: [CGPoint] = []
    var nothingAt: Set<Int> = []         // hit numbers (1-based) that answer nothing
    var asked: [Int] = []
    var slowStep: [Int: Double] = [:]  // this node's role/parent read takes this long
    var nanAfterAsked: Int? = nil      // the clock reads NaN once this many elements were taken up
    var radius: [Int: CGFloat] = [:]   // this node's rectangle has rounded corners: outside them, the next one answers

    func add(_ id: Int, _ r: String, under p: Int, frame: CGRect? = nil) {
        parent[id] = p; role[id] = r
        if let frame { frames[id] = frame }
    }
    func element(_ s: Spec, under p: Int) {
        specs.append(s); add(s.id, s.role, under: p)
    }
    /// Everything in tree order, back to front: window, toolbar, page, elements.
    var stack: [(node: Int, rect: CGRect)] {
        front + specs.reversed().map { ($0.id, $0.frame) } + [(WEB, VIEW), (TOOLBAR, CGRect(x: 0, y: 0, width: 800, height: 100)), (WIN, WINDOW)]
    }
    func spec(_ id: Int) -> Spec { specs.first { $0.id == id }! }
    func move(_ id: Int, to frame: CGRect) {
        if let i = specs.firstIndex(where: { $0.id == id }) { specs[i].frame = frame }
        front = front.map { $0.node == id ? (id, frame) : $0 }
    }

    var reader: HaejoLiveAncestry.Reader<Int> {
        HaejoLiveAncestry.Reader(
            step: { node, timeout in
                self.stepCount += 1; self.stepBudgets.append(timeout); self.clock += self.slowStep[node] ?? self.stepCost
                let r = self.role[node]
                if self.failParent.contains(node) { return (r, .failed) }
                guard let p = self.parent[node] else { return (nil, .failed) }
                return p < 0 ? (r, .top) : (r, .parent(p))
            },
            isWindow: { $0 == WIN },
            same: { $0 == $1 },
            identity: { $0 == WEB ? 99 : $0 + 1000 },
            page: { node, _ in self.clock += self.stepCost; return node == WEB ? PAGE : nil },
            frame: { node, _ in self.clock += self.stepCost; return self.frames[node] })
    }
    func probe(memo: Bool = true) -> HaejoLiveHit.Probe<Int> {
        HaejoLiveHit.Probe(
            hit: { point, timeout in
                self.hitCount += 1; self.hitBudgets.append(timeout); self.hitPoints.append(point)
                self.clock += self.hitCost
                if let at = self.stopAtHit, self.hitCount >= at { self.stopped = true }
                if self.nothingAt.contains(self.hitCount) { return nil }
                return self.stack.first { $0.rect.contains(point) && insideRounded(point, $0.rect, self.radius[$0.node] ?? 0) }?.node
            },
            owner: { self.noOwner.contains($0) ? nil : (self.owner[$0] ?? PID) },
            reader: memo ? reader.memoized() : reader)
    }
    var now: () -> Double { { if let n = self.nanAfterAsked, self.asked.count >= n { return .nan }; return self.clock } }

    func facts(_ s: Spec) -> HaejoLiveFacts {
        var f = HaejoLiveFacts()
        f.role = s.role; f.subrole = s.subrole; f.description = s.label; f.identifier = s.identifier
        f.frame = s.frame; f.enabled = true; f.value = s.value
        f.valueSettable = s.role == "AXTextField"; f.pressable = s.role == "AXButton"
        return f
    }
    /// What liveFreshFacts reads: the batched facts, then the path for a candidate.
    func fresh(_ id: Int, deadline: Double) -> HaejoLiveFacts {
        var f = facts(spec(id))
        if f.candidate {
            HaejoLiveAncestry.context(&f, from: id, reader: reader, now: now, deadline: deadline, stopped: { self.stopped })
        }
        return f
    }
}

let scope = HaejoLiveScope(bundle: "com.apple.Safari", pid: PID, start: 1234.5, windowID: 77, windowFrame: WINDOW,
                           frontPID: PID, onScreen: true, windowFront: true)

func page() -> World {
    let w = World()
    let rows: [(String, String, CGFloat)] = [("trip", "교통비 금액", 150), ("food", "식비 금액", 250), ("books", "도서비 금액", 350)]
    for (n, row) in rows.enumerated() {
        w.element(Spec(id: 20 + n * 2, role: "AXTextField", label: row.1, identifier: "haejo-live-\(row.0)-amount",
                       frame: CGRect(x: 100, y: row.2, width: 160, height: 30), value: "1200"), under: WEB)
        w.element(Spec(id: 21 + n * 2, role: "AXButton", label: "제출", identifier: "haejo-live-\(row.0)-submit",
                       frame: CGRect(x: 300, y: row.2, width: 80, height: 30)), under: WEB)
        // The button's text: an answer inside the button.
        w.add(60 + n, "AXStaticText", under: 21 + n * 2)
        w.front.append((60 + n, CGRect(x: 310, y: row.2 + 5, width: 60, height: 20)))
    }
    w.element(Spec(id: 30, role: "AXButton", label: "도움말", identifier: "help", frame: CGRect(x: 500, y: 450, width: 80, height: 30)), under: WEB)
    w.element(Spec(id: 31, role: "AXRadioButton", label: "탭", identifier: "tab", frame: CGRect(x: 10, y: 20, width: 80, height: 24)), under: TOOLBAR)
    return w
}

func run(_ w: World, deadline: Double? = nil) -> (snapshot: HaejoLiveSnapshot, facts: [(index: Int, facts: HaejoLiveFacts)]) {
    let end = deadline ?? w.clock + 2
    var elements: [(index: Int, facts: HaejoLiveFacts)] = []
    var candidates = 0
    for s in w.specs {
        var f = w.facts(s)
        if f.candidate {
            candidates += 1
            if candidates <= HaejoLive.maxCandidates {
                HaejoLiveAncestry.context(&f, from: s.id, reader: w.reader, now: w.now, deadline: end, stopped: { w.stopped })
            }
        }
        elements.append((s.id, f))
    }
    HaejoLiveOcclusion.observe(&elements, node: { w.asked.append($0); return $0 }, window: WINDOW, pid: PID,
                               probe: w.probe(), now: w.now, deadline: end, stopped: { w.stopped })
    // As liveObserve: a stop or a late read makes the snapshot partial.
    let complete = !w.stopped && w.clock <= end
    return (HaejoLiveSnapshotBuilder.build(epoch: E, obsID: "o1", scope: scope, elements: elements, complete: complete), elements)
}

func name(_ v: HaejoLiveHit.Verdict?) -> String {
    switch v { case .shown: return "shown"; case .covered: return "covered"; case .unknown: return "unknown"; case nil: return "none" }
}

func report(_ w: World, _ r: (snapshot: HaejoLiveSnapshot, facts: [(index: Int, facts: HaejoLiveFacts)])) -> [String: Any] {
    var verdicts: [String: String] = [:]
    var candidateVerdicts: [String] = []
    for e in r.facts {
        verdicts[String(e.index)] = name(e.facts.hit)
        if e.facts.candidate { candidateVerdicts.append(name(e.facts.hit)) }
    }
    let wire = r.snapshot.wire!
    return ["complete": r.snapshot.complete, "items": r.snapshot.items.map { $0.index },
            "bound": r.snapshot.items.filter { !$0.binding.isEmpty }.map { $0.index },
            "labels": (wire["items"] as! [[String: Any]]).map { $0["label"] as! String },
            "verdicts": verdicts, "candidate_verdicts": candidateVerdicts, "asked": w.asked,
            "hits": w.hitCount, "steps": w.stepCount, "elapsed": w.clock - 100, "hit_budgets": w.hitBudgets.map(Double.init),
            "wire": wire, "wire_keys": Array(Set((wire["items"] as! [[String: Any]]).flatMap { $0.keys })).sorted()]
}

var out: [String: Any] = [:]

// -- sample points ---------------------------------------------------------------
do {
    var p: [String: Any] = [:]
    func list(_ points: [CGPoint]) -> [[Double]] { points.map { [Double($0.x), Double($0.y)] } }
    p["field"] = list(HaejoLiveHit.points(CGRect(x: 100, y: 250, width: 160, height: 30), window: WINDOW, viewport: .none, full: true))
    p["centre_only"] = list(HaejoLiveHit.points(CGRect(x: 100, y: 250, width: 160, height: 30), window: WINDOW, viewport: .none, full: false))
    p["clipped_by_view"] = list(HaejoLiveHit.points(CGRect(x: 100, y: 80, width: 160, height: 40), window: WINDOW, viewport: .known(VIEW), full: true))
    p["unknown_view"] = list(HaejoLiveHit.points(CGRect(x: 100, y: 250, width: 160, height: 30), window: WINDOW, viewport: .unknown, full: true))
    p["sliver"] = list(HaejoLiveHit.points(CGRect(x: 100, y: 97, width: 160, height: 6), window: WINDOW, viewport: .known(VIEW), full: true))
    p["outside"] = list(HaejoLiveHit.points(CGRect(x: 900, y: 250, width: 160, height: 30), window: WINDOW, viewport: .none, full: true))
    p["no_frame"] = list(HaejoLiveHit.points(nil, window: WINDOW, viewport: .none, full: true))
    p["nan"] = list(HaejoLiveHit.points(CGRect(x: CGFloat.nan, y: 0, width: 10, height: 10), window: WINDOW, viewport: .none, full: true))
    p["tiny"] = list(HaejoLiveHit.points(CGRect(x: 10, y: 10, width: 4, height: 4), window: WINDOW, viewport: .none, full: true))
    p["full_points"] = FULL
    // Every shape, a 4x4 one too: nine distinct points, all strictly inside
    // its frame; centre and edge middles strictly inside the ellipse it bounds.
    var distinct: [String: Bool] = [:], inEllipse: [String: Bool] = [:]
    let shapes: [(String, CGRect)] = [("pill", CGRect(x: 10, y: 10, width: 80, height: 24)), ("circle", CGRect(x: 10, y: 10, width: 20, height: 20)),
                                      ("four", CGRect(x: 10, y: 10, width: 4, height: 4)), ("wide", CGRect(x: 10, y: 10, width: 400, height: 30)),
                                      ("tall", CGRect(x: 10, y: 10, width: 24, height: 300)), ("field", CGRect(x: 100, y: 250, width: 160, height: 30))]
    for (key, r) in shapes {
        let pts = HaejoLiveHit.points(r, window: WINDOW, viewport: .none, full: true)
        distinct[key] = pts.count == FULL && Set(pts.map { "\($0.x),\($0.y)" }).count == FULL
            && pts.allSatisfy { $0.x > r.minX && $0.x < r.maxX && $0.y > r.minY && $0.y < r.maxY }
        inEllipse[key] = pts.count == FULL && pts.prefix(5).allSatisfy {
            let x = ($0.x - r.midX) / (r.width / 2), y = ($0.y - r.midY) / (r.height / 2)
            return x * x + y * y < 1
        }
    }
    p["distinct_inside"] = distinct
    p["edges_in_ellipse"] = inEllipse
    // Corners rounded by a radius: are all nine points inside the shape? Up to
    // about 7.7 points yes; past that a corner point falls outside (refused).
    var rounded: [String: Bool] = [:]
    for (key, r, radius) in [("field_r6", CGRect(x: 100, y: 250, width: 160, height: 30), CGFloat(6)),
                             ("button_r6", CGRect(x: 300, y: 250, width: 80, height: 30), CGFloat(6)),
                             ("field_r7_5", CGRect(x: 100, y: 250, width: 160, height: 30), CGFloat(7.5)),
                             ("field_r8", CGRect(x: 100, y: 250, width: 160, height: 30), CGFloat(8)),
                             ("field_r10", CGRect(x: 100, y: 250, width: 160, height: 30), CGFloat(10)),
                             ("pill", CGRect(x: 10, y: 10, width: 80, height: 24), CGFloat(12)),
                             ("circle", CGRect(x: 10, y: 10, width: 20, height: 20), CGFloat(10))] {
        let pts = HaejoLiveHit.points(r, window: WINDOW, viewport: .none, full: true)
        rounded[key] = pts.count == FULL && pts.allSatisfy { insideRounded($0, r, radius) }
    }
    p["rounded_all_inside"] = rounded
    out["points"] = p
}

// -- judge ---------------------------------------------------------------------
do {
    var j: [String: Any] = [:]
    let field = CGRect(x: 100, y: 250, width: 160, height: 30)
    let all = HaejoLiveHit.points(field, window: WINDOW, viewport: .none, full: true)
    func judge(_ setup: (World) -> Void, points: [CGPoint] = all, budget: Double = 1, target: Int = 22) -> [String: Any] {
        let w = page()
        setup(w)
        let v = HaejoLiveHit.judge(target, at: points, pid: PID, probe: w.probe(memo: false), now: w.now,
                                   deadline: w.clock + budget, stopped: { w.stopped })
        return ["verdict": name(v), "hits": w.hitCount, "steps": w.stepCount,
                "budgets": (w.hitBudgets + w.stepBudgets).map(Double.init)]
    }
    j["self"] = judge { _ in }
    j["child_text"] = judge({ _ in }, points: HaejoLiveHit.points(CGRect(x: 300, y: 250, width: 80, height: 30), window: WINDOW, viewport: .none, full: true), target: 23)
    j["grandchild"] = judge { w in w.add(70, "AXGroup", under: 22); w.add(71, "AXStaticText", under: 70); w.front.insert((71, CGRect(x: 150, y: 255, width: 60, height: 20)), at: 0) }
    j["sibling_header"] = judge { w in w.add(13, "AXGroup", under: WEB); w.front.insert((13, CGRect(x: 0, y: 240, width: 800, height: 16)), at: 0) }
    j["edge_overlay_right"] = judge { w in w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 240, y: 240, width: 40, height: 60)), at: 0) }
    j["edge_overlay_bottom"] = judge { w in w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 0, y: 274, width: 800, height: 40)), at: 0) }
    j["ancestor_answers"] = judge { w in w.front.insert((WEB, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0) }
    j["other_window"] = judge { w in w.add(80, "AXButton", under: OTHER_WINDOW); w.front.insert((80, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0) }
    j["other_process"] = judge { w in w.add(81, "AXGroup", under: WEB); w.owner[81] = 99; w.front.insert((81, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0) }
    j["nothing_answers"] = judge { w in w.nothingAt = [1] }
    j["nothing_at_last_point"] = judge { w in w.nothingAt = [FULL] }
    // A 1.5-point strip along each edge of the field (160x30 at 100,250).
    func strip(_ rect: CGRect) -> (World) -> Void {
        { w in w.add(50, "AXGroup", under: WEB); w.front.insert((50, rect), at: 0) }
    }
    j["strip_top"] = judge(strip(CGRect(x: 0, y: 250, width: 800, height: 1.5)))
    j["strip_right"] = judge(strip(CGRect(x: 258.5, y: 240, width: 1.5, height: 60)))
    j["strip_bottom"] = judge(strip(CGRect(x: 0, y: 278.5, width: 800, height: 1.5)))
    j["strip_left"] = judge(strip(CGRect(x: 100, y: 240, width: 1.5, height: 60)))
    // A strip thinner than the edge inset is not seen (the stated residual).
    j["strip_right_1pt"] = judge(strip(CGRect(x: 259, y: 240, width: 1, height: 60)))
    // A 3x3 block in each corner of the field.
    j["corner_top_left"] = judge(strip(CGRect(x: 100, y: 250, width: 3, height: 3)))
    j["corner_top_right"] = judge(strip(CGRect(x: 257, y: 250, width: 3, height: 3)))
    j["corner_bottom_right"] = judge(strip(CGRect(x: 257, y: 277, width: 3, height: 3)))
    j["corner_bottom_left"] = judge(strip(CGRect(x: 100, y: 277, width: 3, height: 3)))
    // A 4x4 control: shown at all nine points; a 1.2-point corner block covers it.
    let tinyFrame = CGRect(x: 600, y: 300, width: 4, height: 4)
    let tinyPoints = HaejoLiveHit.points(tinyFrame, window: WINDOW, viewport: .none, full: true)
    func tiny(_ more: @escaping (World) -> Void) -> (World) -> Void {
        { w in w.add(90, "AXButton", under: WEB); w.front.insert((90, tinyFrame), at: 0); more(w) }
    }
    j["tiny_shown"] = judge(tiny { _ in }, points: tinyPoints, target: 90)
    j["tiny_corner_covered"] = judge(tiny { w in w.add(51, "AXGroup", under: WEB)
        w.front.insert((51, CGRect(x: 600, y: 300, width: 1.2, height: 1.2)), at: 0) }, points: tinyPoints, target: 90)
    // Rounded corners: the page answers outside them.
    j["rounded_r6"] = judge { w in w.radius[22] = 6 }
    j["rounded_r10"] = judge { w in w.radius[22] = 10 }
    j["pill_submit"] = judge({ w in w.radius[23] = 15 }, points: HaejoLiveHit.points(CGRect(x: 300, y: 250, width: 80, height: 30), window: WINDOW, viewport: .none, full: true), target: 23)
    // The last probe: late by 5 ms, or in time by 5 ms (each hit 10 ms).
    j["last_probe_late"] = judge({ w in w.hitCost = 0.01 }, budget: 0.085)
    j["last_probe_in_time"] = judge({ w in w.hitCost = 0.01 }, budget: 0.095)
    j["stop_at_last_point"] = judge { w in w.stopAtHit = FULL }
    j["owner_unreadable"] = judge { w in w.add(82, "AXGroup", under: WEB); w.noOwner = [82]; w.front.insert((82, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0) }
    j["parent_unreadable"] = judge { w in w.add(83, "AXGroup", under: WEB); w.failParent = [83]; w.front.insert((83, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0) }
    j["cycle"] = judge { w in w.add(84, "AXGroup", under: 85); w.add(85, "AXGroup", under: 84); w.front.insert((84, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0) }
    j["too_deep"] = judge { w in
        var p = 200
        w.add(p, "AXGroup", under: 22)
        for k in 1...70 { w.add(200 + k, "AXGroup", under: p); p = 200 + k }
        w.front.insert((p, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0)
    }
    j["top_not_application"] = judge { w in w.add(87, "AXGroup", under: -1); w.add(86, "AXGroup", under: 87)
        w.front.insert((86, CGRect(x: 0, y: 0, width: 800, height: 600)), at: 0) }
    j["stop_at_second_point"] = judge { w in w.stopAtHit = 2 }
    j["no_time"] = judge({ _ in }, budget: 0)
    j["time_runs_out"] = judge({ w in w.hitCost = 0.3 }, budget: 0.5)
    j["no_points"] = judge({ _ in }, points: [])
    j["nan_point"] = judge({ _ in }, points: [CGPoint(x: CGFloat.nan, y: 1)])
    out["judge"] = j
}

// -- one observation, through the real builder ------------------------------------
do {
    var o: [String: Any] = [:]
    func observe(_ setup: (World) -> Void, deadline: Double? = nil) -> [String: Any] {
        let w = page(); setup(w)
        return report(w, run(w, deadline: deadline.map { w.clock + $0 }))
    }
    o["base"] = observe { _ in }
    o["header_covers_food"] = observe { w in w.add(13, "AXGroup", under: WEB); w.front.insert((13, CGRect(x: 0, y: 240, width: 800, height: 16)), at: 0) }
    o["inner_box_clips_food"] = observe { w in
        // A scrolling box the page exposes as a plain group (no AXScrollArea):
        // the field's lower part lies past it, where the page behind answers.
        w.add(14, "AXGroup", under: WEB); w.add(15, "AXGroup", under: WEB)
        w.parent[22] = 14
        w.front.insert((15, CGRect(x: 0, y: 272, width: 290, height: 200)), at: 0)
    }
    o["submit_under_overlay"] = observe { w in w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 370, y: 240, width: 40, height: 60)), at: 0) }
    o["help_clipped_by_scroll_area"] = observe { w in
        w.add(16, "AXScrollArea", under: WEB, frame: CGRect(x: 450, y: 400, width: 200, height: 40)); w.parent[30] = 16
    }
    o["help_clipped_unknown_area"] = observe { w in w.add(16, "AXScrollArea", under: WEB); w.parent[30] = 16 }
    o["help_path_unreadable"] = observe { w in w.failParent = [30] }
    o["tab_covered"] = observe { w in w.add(17, "AXGroup", under: WIN); w.front.insert((17, CGRect(x: 0, y: 0, width: 120, height: 60)), at: 0) }
    o["tab_other_process"] = observe { w in w.add(18, "AXGroup", under: WIN); w.owner[18] = 99; w.front.insert((18, CGRect(x: 0, y: 0, width: 120, height: 60)), at: 0) }
    o["generic_submit_lookalike_clipped"] = observe { w in
        w.element(Spec(id: 32, role: "AXButton", label: "Submit", identifier: "other", frame: CGRect(x: 600, y: 500, width: 80, height: 30)), under: WEB)
        w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 590, y: 490, width: 100, height: 50)), at: 0)
    }
    o["generic_amount_lookalike_covered"] = observe { w in
        w.element(Spec(id: 33, role: "AXButton", label: "식비 금액", identifier: "food-help", frame: CGRect(x: 600, y: 500, width: 80, height: 30)), under: WEB)
        w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 590, y: 490, width: 100, height: 50)), at: 0)
    }
    o["duplicates_shown"] = observe { w in
        w.element(Spec(id: 34, role: "AXButton", label: "저장", identifier: "save-a", frame: CGRect(x: 600, y: 300, width: 80, height: 30)), under: WEB)
        w.element(Spec(id: 35, role: "AXButton", label: "저장", identifier: "save-b", frame: CGRect(x: 600, y: 400, width: 80, height: 30)), under: WEB)
    }
    o["duplicates_one_clipped"] = observe { w in
        w.element(Spec(id: 34, role: "AXButton", label: "저장", identifier: "save-a", frame: CGRect(x: 600, y: 300, width: 80, height: 30)), under: WEB)
        w.element(Spec(id: 35, role: "AXButton", label: "저장", identifier: "save-b", frame: CGRect(x: 600, y: 400, width: 80, height: 30)), under: WEB)
        w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 590, y: 390, width: 100, height: 50)), at: 0)
    }
    o["secure_and_unrelated_covered"] = observe { w in
        w.element(Spec(id: 36, role: "AXTextField", label: "비밀번호", identifier: "pw", frame: CGRect(x: 600, y: 300, width: 120, height: 30), subrole: "AXSecureTextField"), under: WEB)
        w.element(Spec(id: 37, role: "AXStaticText", label: "안내", identifier: "", frame: CGRect(x: 600, y: 400, width: 120, height: 30)), under: WEB)
        w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 590, y: 290, width: 140, height: 150)), at: 0)
    }
    o["lookup_out_of_time"] = observe { w in
        for k in 0..<30 {
            w.element(Spec(id: 100 + k, role: "AXButton", label: "버튼\(k)", identifier: "b\(k)",
                           frame: CGRect(x: 430 + CGFloat(k % 5) * 70, y: 120 + CGFloat(k / 5) * 40, width: 60, height: 30)), under: WEB)
        }
        // Nine points per candidate: 54 hits leave the ordinary pass a part of its time.
        w.hitCost = 0.03
    }
    // Ordinary controls whose reads did not all answer, or were never made.
    o["ordinary_nothing_answers"] = observe { w in w.nothingAt = [6 * FULL + 1] }
    o["ordinary_owner_unreadable"] = observe { w in
        w.add(52, "AXGroup", under: WEB); w.noOwner = [52]; w.front.insert((52, CGRect(x: 530, y: 455, width: 20, height: 20)), at: 0)
    }
    o["ordinary_parent_unreadable_at_hit"] = observe { w in
        w.add(53, "AXGroup", under: WEB); w.failParent = [53]; w.front.insert((53, CGRect(x: 530, y: 455, width: 20, height: 20)), at: 0)
    }
    o["ordinary_read_late"] = observe { w in w.slowStep[30] = 0.6 }
    o["ordinary_stopped"] = observe { w in w.stopAtHit = 6 * FULL + 1 }
    o["ordinary_clock_unusable"] = observe { w in w.nanAfterAsked = 7 }
    // A control left unexamined shares its name with one shown before it.
    o["unexamined_lookalike"] = observe { w in
        for k in 0..<30 {
            w.element(Spec(id: 100 + k, role: "AXButton", label: k == 29 ? "버튼0" : "버튼\(k)", identifier: "b\(k)",
                           frame: CGRect(x: 430 + CGFloat(k % 5) * 70, y: 120 + CGFloat(k / 5) * 40, width: 60, height: 30)), under: WEB)
        }
        w.hitCost = 0.03
    }
    // Small screen, nothing in the way: every ordinary control examined fast.
    o["small_screen"] = observe { w in
        for k in 0..<5 {
            w.element(Spec(id: 100 + k, role: "AXButton", label: "버튼\(k)", identifier: "b\(k)",
                           frame: CGRect(x: 430 + CGFloat(k) * 70, y: 120, width: 60, height: 30)), under: WEB)
        }
    }
    o["candidates_out_of_time"] = observe({ w in w.hitCost = 0.004 }, deadline: 0.06)
    o["stop_during_candidates"] = observe { w in w.stopAtHit = FULL + 2 }
    // Thin covers on a would-be target, and its last probe unanswered.
    o["strip_on_food"] = observe { w in w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 258.5, y: 240, width: 1.5, height: 60)), at: 0) }
    o["corner_on_food"] = observe { w in w.add(50, "AXGroup", under: WEB); w.front.insert((50, CGRect(x: 100, y: 277, width: 3, height: 3)), at: 0) }
    o["last_candidate_last_probe_unanswered"] = observe { w in w.nothingAt = [6 * FULL] }
    o["over_candidate_budget"] = observe { w in
        for k in 0..<12 {
            w.element(Spec(id: 140 + k, role: "AXTextField", label: "항목\(k) 금액", identifier: "haejo-live-x\(k)-amount",
                           frame: CGRect(x: 450, y: 110 + CGFloat(k) * 36, width: 120, height: 30), value: "1"), under: WEB)
        }
    }
    // Twenty controls deep in one shared path: its reads are made once.
    o["shared_path"] = observe { w in
        var p = WEB
        for k in 0..<10 { w.add(300 + k, "AXGroup", under: p); p = 300 + k }
        for k in 0..<20 {
            w.element(Spec(id: 400 + k, role: "AXButton", label: "깊은\(k)", identifier: "deep\(k)",
                           frame: CGRect(x: 430 + CGFloat(k % 5) * 70, y: 120 + CGFloat(k / 5) * 40, width: 60, height: 30)), under: p)
        }
    }
    out["observe"] = o
}

// -- the recheck before the one input -------------------------------------------
do {
    var r: [String: Any] = [:]
    func act(_ kind: HaejoLiveKind, focus: Bool = false, after: (World) -> Void, duringFocus: ((World) -> Void)? = nil) -> [String: Any] {
        let w = page()
        let snap = run(w).snapshot
        let index = kind == .amount ? 22 : 23
        guard let item = snap.item(index), item.kind == kind, !item.binding.isEmpty else { return ["error": "not bound"] }
        after(w)
        w.asked = []
        var writes = 0, presses = 0, rechecks = 0
        let guardrail = HaejoLiveGuard(
            stopped: { w.stopped }, callerGone: { false }, currentEpoch: { E },
            observationCurrent: { true }, scopeCurrent: { true }, foreground: { true },
            freshBinding: {
                let deadline = w.clock + HaejoLive.recheckSeconds
                let facts = w.fresh(index, deadline: deadline)
                var pair: (index: Int, node: Int, facts: HaejoLiveFacts)? = nil
                if let p = item.pairedIndex { pair = (p, p, w.fresh(p, deadline: deadline)) }
                return HaejoLiveOcclusion.binding(epoch: E, scope: scope, index: index, node: index, facts: facts, pair: pair,
                                                  probe: w.probe(), now: w.now, deadline: deadline, stopped: { w.stopped })
            })
        let action: HaejoLiveAction = kind == .amount ? .setAmount(index: index, digits: "3000") : .press(index: index)
        let io = HaejoLiveIO(
            recheck: { rechecks += 1; return guardrail.problem(epoch: E, binding: item.binding) },
            halted: { guardrail.standing(epoch: E) },
            needsFocus: focus, isFocused: { false },
            focusQuietly: { duringFocus?(w); return true }, focusIsExact: { true }, activated: { false },
            write: { _ in writes += 1; return .success }, read: { "3000" },
            press: { presses += 1; return .success }, settle: { _, done in done() })
        let reply = HaejoLiveDispatch.perform(action, epoch: E, obsID: "o1", io: io)
        return ["type": reply["type"] as? String ?? "", "error": reply["error"] as? String ?? "",
                "effect": reply["effect"] as? String ?? "", "writes": writes, "presses": presses, "rechecks": rechecks,
                "hits": w.hitCount]
    }
    func cover(_ rect: CGRect, owner: Int32? = nil) -> (World) -> Void {
        { w in w.add(50, "AXGroup", under: WEB); if let owner { w.owner[50] = owner }; w.front.insert((50, rect), at: 0) }
    }
    r["amount_unchanged"] = act(.amount, after: { _ in })
    r["submit_unchanged"] = act(.submit, after: { _ in })
    r["amount_covered_after_card"] = act(.amount, after: cover(CGRect(x: 0, y: 240, width: 800, height: 16)))
    r["amount_edge_covered_after_card"] = act(.amount, after: cover(CGRect(x: 250, y: 240, width: 20, height: 60)))
    r["submit_target_covered"] = act(.submit, after: cover(CGRect(x: 370, y: 240, width: 40, height: 60)))
    r["submit_pair_covered"] = act(.submit, after: cover(CGRect(x: 90, y: 255, width: 60, height: 35)))
    r["submit_pair_other_process"] = act(.submit, after: cover(CGRect(x: 90, y: 245, width: 60, height: 30), owner: 99))
    r["amount_covered_after_focus"] = act(.amount, focus: true, after: { _ in },
                                          duringFocus: cover(CGRect(x: 0, y: 240, width: 800, height: 16)))
    r["amount_focus_unchanged"] = act(.amount, focus: true, after: { _ in })
    r["scrolled_after_card"] = act(.amount, after: { w in w.move(22, to: CGRect(x: 100, y: 210, width: 160, height: 30)) })
    r["scrolled_into_clipping_box"] = act(.amount, after: { w in
        w.add(14, "AXGroup", under: WEB); w.add(15, "AXGroup", under: WEB); w.parent[22] = 14
        w.front.insert((15, CGRect(x: 0, y: 270, width: 290, height: 200)), at: 0)
    })
    r["submit_scrolled_under_toolbar"] = act(.submit, after: { w in
        // The page scrolled: the pair now lies partly past the page's scroll area.
        w.move(22, to: CGRect(x: 100, y: 90, width: 160, height: 30)); w.move(23, to: CGRect(x: 300, y: 90, width: 80, height: 30))
    })
    r["stop_during_hit"] = act(.amount, after: { w in w.stopAtHit = w.hitCount + 2 })
    r["submit_stop_during_pair_hit"] = act(.submit, after: { w in w.stopAtHit = w.hitCount + FULL + 2 })
    // After the card: a 1.5-point strip on each edge, a 3x3 block in each corner.
    r["amount_strip_top"] = act(.amount, after: cover(CGRect(x: 0, y: 250, width: 800, height: 1.5)))
    r["amount_strip_right"] = act(.amount, after: cover(CGRect(x: 258.5, y: 240, width: 1.5, height: 60)))
    r["amount_strip_bottom"] = act(.amount, after: cover(CGRect(x: 0, y: 278.5, width: 800, height: 1.5)))
    r["amount_strip_left"] = act(.amount, after: cover(CGRect(x: 100, y: 240, width: 1.5, height: 60)))
    r["amount_corner_top_left"] = act(.amount, after: cover(CGRect(x: 100, y: 250, width: 3, height: 3)))
    r["amount_corner_top_right"] = act(.amount, after: cover(CGRect(x: 257, y: 250, width: 3, height: 3)))
    r["amount_corner_bottom_right"] = act(.amount, after: cover(CGRect(x: 257, y: 277, width: 3, height: 3)))
    r["amount_corner_bottom_left"] = act(.amount, after: cover(CGRect(x: 100, y: 277, width: 3, height: 3)))
    r["submit_target_corner"] = act(.submit, after: cover(CGRect(x: 377, y: 250, width: 3, height: 3)))
    r["submit_pair_corner"] = act(.submit, after: cover(CGRect(x: 100, y: 277, width: 3, height: 3)))
    r["submit_pair_strip"] = act(.submit, after: cover(CGRect(x: 100, y: 240, width: 1.5, height: 60)))
    // After the card: the field's last probe goes unanswered, or the stop lands on it.
    r["amount_last_probe_unanswered"] = act(.amount, after: { w in w.nothingAt = [w.hitCount + FULL] })
    r["submit_pair_last_probe_unanswered"] = act(.submit, after: { w in w.nothingAt = [w.hitCount + 2 * FULL] })
    r["amount_stop_at_last_probe"] = act(.amount, after: { w in w.stopAtHit = w.hitCount + FULL })
    r["other_window_in_front"] = act(.amount, after: { w in
        w.add(80, "AXButton", under: OTHER_WINDOW); w.front.insert((80, CGRect(x: 0, y: 200, width: 800, height: 200)), at: 0)
    })
    out["recheck"] = r
}

print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
