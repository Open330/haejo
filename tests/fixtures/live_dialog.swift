// Compiled with the REAL helper/LiveDirective.swift in a temporary directory by
// tests/test_live_dialog.py. A made-up app (integer nodes, parents, roles,
// subroles, scroll-area frames and a front-to-back stack of hit rectangles)
// answers the production HaejoLiveSnapshotBuilder.dialogCollisions,
// HaejoLiveFacts.webDialog, HaejoLiveOcclusion.observe / proveWebDialogs and
// HaejoLiveSnapshotBuilder.build. No AX, app, screen, input or network.
//
// stdout {"collisions": …, "build": …, "observe": …}

import Foundation
import CoreGraphics
import ApplicationServices

let PID: Int32 = 4242
let E = "0123456789abcdef0123456789abcdef"
let PAGE = "http://127.0.0.1:8765/expense"
let WINDOW = CGRect(x: 0, y: 0, width: 800, height: 600)
let VIEW = CGRect(x: 0, y: 100, width: 800, height: 500)
let APP = 0, WIN = 1, OTHER_WINDOW = 2, TOOLBAR = 10, PAGE_SCROLL = 11, WEB = 12
let DIALOG = 13, INNER = 14, NESTED_WEB = 15, WRAP = 16
let DIALOG_RECT = CGRect(x: 450, y: 150, width: 300, height: 280)
let DIALOG_SAVE = 45, DIALOG_CANCEL = 46
let DIALOG_SAVE_FRAME = CGRect(x: 620, y: 380, width: 90, height: 30)

struct Spec {
    var id: Int
    var role: String
    var label: String
    var identifier: String
    var frame: CGRect
    var value: String? = nil
    var enabled = true
}

final class World {
    var parent: [Int: Int] = [APP: -1, WIN: APP, OTHER_WINDOW: APP, TOOLBAR: WIN, PAGE_SCROLL: WIN, WEB: PAGE_SCROLL]
    var role: [Int: String] = [APP: "AXApplication", WIN: "AXWindow", OTHER_WINDOW: "AXWindow", TOOLBAR: "AXToolbar",
                               PAGE_SCROLL: "AXScrollArea", WEB: "AXWebArea"]
    /// What a subrole read answers; absent: nil (unreadable).
    var subroles: [Int: String] = [:]
    var frames: [Int: CGRect] = [PAGE_SCROLL: VIEW]
    var owner: [Int: Int32] = [:]
    var failParent: Set<Int> = []
    /// Front to back; the first rectangle holding the point answers.
    var front: [(node: Int, rect: CGRect)] = []
    var specs: [Spec] = []
    var clock = 100.0
    var hitCost = 0.001, stepCost = 0.0002, subroleCost = 0.0002
    var stopped = false
    var stopAtSubrole = false
    var hitCount = 0, subroleReads: [Int] = []
    var nothingAt: Set<Int> = []
    var withSubrole = true
    /// Every webDialog flag set true before the observation (it must be cleared).
    var stale = false

    func add(_ id: Int, _ r: String, under p: Int, frame: CGRect? = nil) {
        parent[id] = p; role[id] = r
        if let frame { frames[id] = frame }
    }
    func element(_ s: Spec, under p: Int) { specs.append(s); add(s.id, s.role, under: p) }
    func spec(_ id: Int) -> Spec { specs.first { $0.id == id }! }
    func edit(_ id: Int, _ change: (inout Spec) -> Void) {
        if let i = specs.firstIndex(where: { $0.id == id }) { change(&specs[i]); role[id] = specs[i].role }
    }
    /// Front list first, then elements (later ones in front), then the page and the window.
    var stack: [(node: Int, rect: CGRect)] {
        front + specs.reversed().map { ($0.id, $0.frame) }
            + [(WEB, VIEW), (TOOLBAR, CGRect(x: 0, y: 0, width: 800, height: 100)), (WIN, WINDOW)]
    }

    var reader: HaejoLiveAncestry.Reader<Int> {
        HaejoLiveAncestry.Reader(
            step: { node, _ in
                self.clock += self.stepCost
                let r = self.role[node]
                if self.failParent.contains(node) { return (r, .failed) }
                guard let p = self.parent[node] else { return (nil, .failed) }
                return p < 0 ? (r, .top) : (r, .parent(p))
            },
            isWindow: { $0 == WIN },
            same: { $0 == $1 },
            identity: { $0 == WEB ? 99 : $0 + 1000 },
            page: { node, _ in self.clock += self.stepCost; return node == WEB || node == NESTED_WEB ? PAGE : nil },
            frame: { node, _ in self.clock += self.stepCost; return self.frames[node] })
    }
    func probe() -> HaejoLiveHit.Probe<Int> {
        var p = HaejoLiveHit.Probe<Int>(
            hit: { point, _ in
                self.hitCount += 1; self.clock += self.hitCost
                if self.nothingAt.contains(self.hitCount) { return nil }
                return self.stack.first { $0.rect.contains(point) }?.node
            },
            owner: { self.owner[$0] ?? PID },
            reader: reader.memoized())
        if withSubrole {
            p.subrole = { node, _ in
                self.subroleReads.append(node); self.clock += self.subroleCost
                if self.stopAtSubrole { self.stopped = true }
                return self.subroles[node]
            }
        }
        return p
    }
    var now: () -> Double { { self.clock } }

    func facts(_ s: Spec) -> HaejoLiveFacts {
        var f = HaejoLiveFacts()
        f.role = s.role; f.description = s.label; f.identifier = s.identifier
        f.frame = s.frame; f.enabled = s.enabled; f.value = s.value
        f.valueSettable = s.role == "AXTextField"; f.pressable = s.role == "AXButton"
        if stale { f.webDialog = true }
        return f
    }
}

func scope(_ bundle: String = "com.apple.Safari", front: Int32 = PID, onScreen: Bool = true,
           windowFront: Bool = true) -> HaejoLiveScope {
    HaejoLiveScope(bundle: bundle, pid: PID, start: 1234.5, windowID: 77, windowFrame: WINDOW,
                   frontPID: front, onScreen: onScreen, windowFront: windowFront)
}

/// The expense page (three rows, help, a tab), four same-named ordinary
/// look-alikes of 저장 (enabled, disabled, "Save", "저장 버튼"), and a web
/// dialog (AXGroup AXApplicationDialog > AXGroup) over them holding 취소 and 저장.
func page(lookalikes: Bool = true) -> World {
    let w = World()
    let rows: [(String, String, CGFloat)] = [("trip", "교통비 금액", 150), ("food", "식비 금액", 250), ("books", "도서비 금액", 350)]
    for (n, row) in rows.enumerated() {
        w.element(Spec(id: 20 + n * 2, role: "AXTextField", label: row.1, identifier: "haejo-live-\(row.0)-amount",
                       frame: CGRect(x: 100, y: row.2, width: 160, height: 30), value: "1200"), under: WEB)
        w.element(Spec(id: 21 + n * 2, role: "AXButton", label: "제출", identifier: "haejo-live-\(row.0)-submit",
                       frame: CGRect(x: 300, y: row.2, width: 80, height: 30)), under: WEB)
    }
    w.element(Spec(id: 30, role: "AXButton", label: "도움말", identifier: "help", frame: CGRect(x: 500, y: 450, width: 80, height: 30)), under: WEB)
    w.element(Spec(id: 31, role: "AXRadioButton", label: "탭", identifier: "tab", frame: CGRect(x: 10, y: 20, width: 80, height: 24)), under: TOOLBAR)
    if lookalikes {
        w.element(Spec(id: 40, role: "AXButton", label: "저장", identifier: "save-page", frame: CGRect(x: 460, y: 180, width: 80, height: 30)), under: WEB)
        w.element(Spec(id: 41, role: "AXButton", label: "저장", identifier: "save-old", frame: CGRect(x: 560, y: 180, width: 80, height: 30), enabled: false), under: WEB)
        w.element(Spec(id: 42, role: "AXButton", label: "Save", identifier: "save-en", frame: CGRect(x: 460, y: 260, width: 80, height: 30)), under: WEB)
        w.element(Spec(id: 43, role: "AXButton", label: "저장 버튼", identifier: "save-btn", frame: CGRect(x: 560, y: 260, width: 80, height: 30), enabled: false), under: WEB)
    }
    w.add(DIALOG, "AXGroup", under: WEB); w.subroles[DIALOG] = "AXApplicationDialog"
    w.add(INNER, "AXGroup", under: DIALOG); w.subroles[INNER] = "AXGroupSubrole"
    w.element(Spec(id: DIALOG_CANCEL, role: "AXButton", label: "취소", identifier: "dlg-cancel", frame: CGRect(x: 480, y: 380, width: 90, height: 30)), under: INNER)
    w.element(Spec(id: DIALOG_SAVE, role: "AXButton", label: "저장", identifier: "dlg-save", frame: DIALOG_SAVE_FRAME), under: INNER)
    let dialogFront: [(node: Int, rect: CGRect)] = [(DIALOG_SAVE, DIALOG_SAVE_FRAME),
                                                    (DIALOG_CANCEL, w.spec(DIALOG_CANCEL).frame), (DIALOG, DIALOG_RECT)]
    w.front.insert(contentsOf: dialogFront, at: 0)
    return w
}

func name(_ v: HaejoLiveHit.Verdict?) -> String {
    switch v { case .shown: return "shown"; case .covered: return "covered"; case .unknown: return "unknown"; case nil: return "none" }
}

func describe(_ snapshot: HaejoLiveSnapshot, _ elements: [(index: Int, facts: HaejoLiveFacts)]) -> [String: Any] {
    let wire = snapshot.wire!
    let items = wire["items"] as! [[String: Any]]
    let text = String(data: try! JSONSerialization.data(withJSONObject: wire, options: [.sortedKeys]), encoding: .utf8)!
    return ["complete": snapshot.complete, "items": snapshot.items.map { $0.index },
            "bound": snapshot.items.filter { !$0.binding.isEmpty }.map { $0.index },
            "kinds": snapshot.items.filter { $0.kind != nil }.map { $0.index },
            "labels": items.map { $0["label"] as! String },
            "identifiers": items.map { $0["identifier"] as! String },
            "values": items.map { $0["value"] as! String },
            "bindings": Dictionary(uniqueKeysWithValues: items.map { ($0["identifier"] as! String, $0["binding"] as! String) }),
            "web_dialog": elements.filter { $0.facts.webDialog }.map { $0.index },
            "wire": wire, "wire_text": text,
            "wire_keys": Array(Set(items.flatMap { $0.keys })).sorted(), "top_keys": Array(wire.keys).sorted()]
}

var out: [String: Any] = [:]

// -- the proof's sample points -------------------------------------------------------
do {
    func list(_ points: [CGPoint]) -> [[Double]] { points.map { [Double($0.x), Double($0.y)] } }
    out["points"] = [
        "dialog": list(HaejoLiveHit.webDialogPoints(DIALOG_SAVE_FRAME, window: WINDOW, viewport: .known(VIEW))),
        "full": list(HaejoLiveHit.points(DIALOG_SAVE_FRAME, window: WINDOW, viewport: .known(VIEW), full: true)),
        "outside": list(HaejoLiveHit.webDialogPoints(CGRect(x: 900, y: 380, width: 90, height: 30), window: WINDOW, viewport: .none)),
        "unknown_view": list(HaejoLiveHit.webDialogPoints(DIALOG_SAVE_FRAME, window: WINDOW, viewport: .unknown)),
        "corner_inset": Double(HaejoLiveHit.webDialogCornerInset), "full_points": HaejoLiveHit.fullPoints,
    ] as [String: Any]
}

// -- dialogCollisions on facts alone ------------------------------------------------
func fact(_ label: String, _ frame: CGRect, _ hit: HaejoLiveHit.Verdict?, role: String = "AXButton",
          identifier: String = "", enabled: Bool = true, viewport: HaejoLiveViewport = .none) -> HaejoLiveFacts {
    var f = HaejoLiveFacts()
    f.role = role; f.description = label; f.identifier = identifier.isEmpty ? "id-\(Int(frame.minX))-\(Int(frame.minY))" : identifier
    f.frame = frame; f.enabled = enabled; f.hit = hit; f.viewport = viewport
    f.pressable = role == "AXButton"
    return f
}
let SHOWN_FRAME = CGRect(x: 600, y: 380, width: 90, height: 30)
func baseFacts() -> [(index: Int, facts: HaejoLiveFacts)] {
    [(45, fact("저장", SHOWN_FRAME, .shown, identifier: "dlg-save")),
     (40, fact("저장", CGRect(x: 460, y: 180, width: 80, height: 30), .covered)),
     (41, fact("저장", CGRect(x: 560, y: 180, width: 80, height: 30), .covered, enabled: false)),
     (42, fact("Save", CGRect(x: 460, y: 260, width: 80, height: 30), .covered)),
     (43, fact("저장 버튼", CGRect(x: 560, y: 260, width: 80, height: 30), .covered, enabled: false)),
     (30, fact("도움말", CGRect(x: 500, y: 450, width: 80, height: 30), .shown))]
}
do {
    var c: [String: Any] = [:]
    func collide(_ change: (inout [(index: Int, facts: HaejoLiveFacts)]) -> Void) -> [Int] {
        var e = baseFacts(); change(&e)
        return HaejoLiveSnapshotBuilder.dialogCollisions(e, window: WINDOW).map { e[$0].index }
    }
    let clip = HaejoLiveViewport.known(CGRect(x: 0, y: 100, width: 800, height: 290))   // ends at y 390
    c["base"] = collide { _ in }
    c["one_twin"] = collide { e in e = [e[0], e[1]] }
    c["no_twin"] = collide { e in e = [e[0], e[5]] }
    c["no_shown"] = collide { e in e.remove(at: 0) }
    c["twin_unasked"] = collide { e in e[2].facts.hit = nil }
    c["twin_unknown"] = collide { e in e[3].facts.hit = .unknown }
    c["twin_shown_enabled"] = collide { e in e[1].facts.hit = .shown }
    c["twin_shown_disabled"] = collide { e in e[2].facts.hit = .shown }
    c["twin_path_unknown"] = collide { e in e[1].facts.ancestryUnknown = true }
    c["twin_clipped"] = collide { e in e[1].facts.frame = CGRect(x: 460, y: 370, width: 80, height: 30); e[1].facts.viewport = clip }
    c["twin_viewport_unknown"] = collide { e in e[1].facts.viewport = .unknown }
    c["twin_tiny"] = collide { e in e[1].facts.frame = CGRect(x: 460, y: 180, width: 3, height: 3) }
    // Outside the window: never listed and never hid a name before either.
    c["twin_outside_window"] = collide { e in e.append((47, fact("저장", CGRect(x: 900, y: 180, width: 80, height: 30), .unknown))) }
    c["shown_disabled"] = collide { e in e[0].facts.enabled = false }
    c["shown_link"] = collide { e in e[0].facts.role = "AXLink" }
    c["shown_text_field"] = collide { e in e[0].facts.role = "AXTextField" }
    c["shown_path_unknown"] = collide { e in e[0].facts.ancestryUnknown = true }
    c["shown_clipped"] = collide { e in e[0].facts.viewport = clip }
    c["shown_viewport_unknown"] = collide { e in e[0].facts.viewport = .unknown }
    c["shown_secure"] = collide { e in e[0].facts.subrole = "AXSecureTextField" }
    c["candidate_visible"] = collide { e in e.append((48, fact("저장", CGRect(x: 100, y: 500, width: 80, height: 30), .shown, identifier: "haejo-live-save-submit"))) }
    c["candidate_covered"] = collide { e in e.append((48, fact("저장", CGRect(x: 560, y: 320, width: 80, height: 30), .covered, identifier: "haejo-live-save-submit"))) }
    c["candidate_offscreen"] = collide { e in e.append((48, fact("저장", CGRect(x: 900, y: 320, width: 80, height: 30), .unknown, identifier: "haejo-live-save-submit"))) }
    c["candidate_unasked"] = collide { e in e.append((48, fact("저장", CGRect(x: 0, y: 700, width: 80, height: 30), nil, identifier: "haejo-live-save-submit"))) }
    c["candidate_amount_named"] = collide { e in e[1].facts = fact("저장 금액", CGRect(x: 100, y: 500, width: 160, height: 30), .covered, role: "AXTextField", identifier: "haejo-live-save-amount") }
    c["no_covered_anywhere"] = collide { e in for i in 1...4 { e[i].facts.hit = .unknown } }
    out["collisions"] = c
}

// -- build with webDialog on made-up facts --------------------------------------------
do {
    var b: [String: Any] = [:]
    func build(_ s: HaejoLiveScope = scope(), complete: Bool = true, flag: Int? = 45,
               _ change: (inout [(index: Int, facts: HaejoLiveFacts)]) -> Void = { _ in }) -> [String: Any] {
        var e = baseFacts(); change(&e)
        if let flag, let i = e.firstIndex(where: { $0.index == flag }) { e[i].facts.webDialog = true }
        let snap = HaejoLiveSnapshotBuilder.build(epoch: E, obsID: "o1", scope: s, elements: e, complete: complete)
        return describe(snap, e)
    }
    b["safari"] = build()
    b["stp"] = build(scope("com.apple.SafariTechnologyPreview"))
    b["not_proven"] = build(flag: nil)
    b["flag_on_twin"] = build(flag: 40)
    b["chrome"] = build(scope("com.google.Chrome"))
    b["unknown_bundle"] = build(scope(""))
    b["safari_lookalike_bundle"] = build(scope("com.apple.Safari.helper"))
    b["background_app"] = build(scope(front: 99))
    b["window_not_front"] = build(scope(windowFront: false))
    b["off_screen"] = build(scope(onScreen: false))
    b["read_partial"] = build(complete: false)
    b["twin_unknown"] = build { e in e[1].facts.hit = .unknown }
    b["duplicate_shown"] = build { e in e[2].facts.hit = .shown }
    b["candidate_covered"] = build { e in e.append((48, fact("저장", CGRect(x: 560, y: 320, width: 80, height: 30), .covered, identifier: "haejo-live-save-submit"))) }
    b["candidate_offscreen"] = build { e in e.append((48, fact("저장", CGRect(x: 900, y: 320, width: 80, height: 30), .unknown, identifier: "haejo-live-save-submit"))) }
    out["build"] = b
}

// -- one observation: observe (with proveWebDialogs) then build -----------------------------
func run(_ w: World, scope s: HaejoLiveScope = scope()) -> [String: Any] {
    let end = w.clock + 2
    var elements: [(index: Int, facts: HaejoLiveFacts)] = []
    for spec in w.specs {
        var f = w.facts(spec)
        if f.candidate {
            HaejoLiveAncestry.context(&f, from: spec.id, reader: w.reader, now: w.now, deadline: end, stopped: { w.stopped })
        }
        elements.append((spec.id, f))
    }
    HaejoLiveOcclusion.observe(&elements, node: { $0 }, window: WINDOW, pid: PID, probe: w.probe(), now: w.now,
                               deadline: end, stopped: { w.stopped })
    let complete = !w.stopped && w.clock <= end
    let snap = HaejoLiveSnapshotBuilder.build(epoch: E, obsID: "o1", scope: s, elements: elements, complete: complete)
    var r = describe(snap, elements)
    var verdicts: [String: String] = [:]
    for e in elements { verdicts[String(e.index)] = name(e.facts.hit) }
    r["verdicts"] = verdicts
    r["subrole_reads"] = w.subroleReads
    r["read_complete"] = complete
    r["collisions"] = HaejoLiveSnapshotBuilder.dialogCollisions(elements, window: WINDOW).map { elements[$0].index }
    return r
}
do {
    var o: [String: Any] = [:]
    func observe(_ s: HaejoLiveScope = scope(), lookalikes: Bool = true, _ setup: (World) -> Void = { _ in }) -> [String: Any] {
        let w = page(lookalikes: lookalikes); setup(w)
        return run(w, scope: s)
    }
    func candidate(_ frame: CGRect) -> (World) -> Void {
        { w in w.element(Spec(id: 48, role: "AXButton", label: "저장", identifier: "haejo-live-save-submit", frame: frame), under: WEB) }
    }
    o["safari"] = observe()
    o["stp"] = observe(scope("com.apple.SafariTechnologyPreview"))
    o["chrome"] = observe(scope("com.google.Chrome"))
    o["unknown_bundle"] = observe(scope(""))
    o["background_app"] = observe(scope(front: 99))
    o["window_not_front"] = observe(scope(windowFront: false))
    o["off_screen"] = observe(scope(onScreen: false))
    o["no_collision"] = observe(lookalikes: false)
    o["no_subrole_reader"] = observe { w in w.withSubrole = false; w.stale = true }
    o["stale_flags_cleared"] = observe { w in w.stale = true; w.subroles[DIALOG] = nil }
    o["subrole_unreadable"] = observe { w in w.subroles[DIALOG] = nil }
    o["not_a_dialog"] = observe { w in w.subroles[DIALOG] = "AXLandmarkMain" }
    o["dialog_not_a_group"] = observe { w in w.role[DIALOG] = "AXSheet" }
    o["dialog_above_web_area"] = observe { w in
        w.subroles[DIALOG] = nil
        w.add(WRAP, "AXGroup", under: PAGE_SCROLL); w.parent[WEB] = WRAP; w.subroles[WRAP] = "AXApplicationDialog"
    }
    o["native_dialog"] = observe { w in w.parent[DIALOG] = WIN }
    o["nested_web_dialog"] = observe { w in w.add(NESTED_WEB, "AXWebArea", under: WEB); w.parent[DIALOG] = NESTED_WEB }
    o["dialog_button_corner_covered"] = observe { w in
        w.add(50, "AXGroup", under: WEB)
        // 5x5 over the bottom-right corner: the centre (ordinary pass) shows the
        // button; the proof's corner point 3.5 inside both edges does not.
        w.front.insert((50, CGRect(x: DIALOG_SAVE_FRAME.maxX - 5, y: DIALOG_SAVE_FRAME.maxY - 5, width: 5, height: 5)), at: 0)
    }
    o["dialog_button_disabled"] = observe { w in w.edit(DIALOG_SAVE) { $0.enabled = false } }
    o["dialog_button_link"] = observe { w in w.edit(DIALOG_SAVE) { $0.role = "AXLink" } }
    o["dialog_button_clipped"] = observe { w in
        w.add(WRAP, "AXScrollArea", under: INNER, frame: CGRect(x: 460, y: 160, width: 280, height: 235)); w.parent[DIALOG_SAVE] = WRAP
    }
    o["duplicate_visible"] = observe { w in
        w.element(Spec(id: 47, role: "AXButton", label: "저장", identifier: "save-footer", frame: CGRect(x: 100, y: 500, width: 80, height: 30)), under: WEB)
    }
    o["duplicate_visible_disabled"] = observe { w in
        w.element(Spec(id: 47, role: "AXButton", label: "저장", identifier: "save-footer", frame: CGRect(x: 100, y: 500, width: 80, height: 30), enabled: false), under: WEB)
    }
    // Hits: six candidates x 9, then help (55), tab (56), the first look-alike (57).
    o["twin_unanswered"] = observe { w in w.nothingAt = [6 * HaejoLiveHit.fullPoints + 3] }
    o["twin_path_unreadable"] = observe { w in w.failParent = [40] }
    o["twin_clipped"] = observe { w in
        w.add(WRAP, "AXScrollArea", under: WEB, frame: CGRect(x: 450, y: 150, width: 300, height: 45)); w.parent[40] = WRAP
    }
    o["stopped_during_proof"] = observe { w in w.stopAtSubrole = true }
    o["no_time_for_proof"] = observe { w in w.subroleCost = 1 }
    o["hidden_submit_candidate"] = observe(scope(), lookalikes: true, candidate(CGRect(x: 560, y: 320, width: 80, height: 30)))
    o["offscreen_submit_candidate"] = observe(scope(), lookalikes: true, candidate(CGRect(x: 900, y: 320, width: 80, height: 30)))
    o["visible_submit_candidate"] = observe(scope(), lookalikes: true, candidate(CGRect(x: 100, y: 500, width: 80, height: 30)))
    o["full_page_modal"] = observe { w in
        w.add(49, "AXGroup", under: WEB)
        w.front.insert((49, CGRect(x: 0, y: 100, width: 800, height: 500)), at: 3)   // behind the dialog
    }
    out["observe"] = o
}

print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
