// Test-only: the Live scroll observation's structural walk
// (helper/LiveDirective.swift, HaejoLiveScroll.collect) fed made-up trees.
// Compiled together with the REAL LiveDirective.swift; no AX element, app,
// window, screen, pointer or input is touched. Prints one JSON object of named
// results; tests/test_live_scroll_structure.py judges them.

import ApplicationServices
import CoreGraphics
import Foundation

var results: [String: Any] = [:]
func put(_ name: String, _ value: Any) { results[name] = value }
let pid: Int32 = 42

// MARK: - Made-up trees

final class World {
    var role: [String] = []
    /// nil: AXChildren unsupported (an ordinary leaf).
    var kids: [[Int]?] = []
    var owner: [Int32?] = []
    var failRole: Set<Int> = []
    var emptyRole: Set<Int> = []
    var failKids: Set<Int> = []
    var miscount: Set<Int> = []
    var lateAfterReads = Int.max
    var stopAfterReads = Int.max
    /// After this many messages, `change` runs once (the app changes mid-walk).
    var changeAfterReads = Int.max
    var change: ((World) -> Void)? = nil
    var cost = 0.000_05
    var t = 0.0
    var reads = 0
    var counts = 0
    var readsAfterStop = 0
    var stopSeen = false
    var readOrder: [Int] = []
    // Safari's WebKit wrapper (HaejoLiveScroll.wrapperChild): off unless set.
    var useWrapper = false
    var parentOverride: [Int: Int?] = [:]
    var windowOverride: [Int: Int?] = [:]
    var topOverride: [Int: Int?] = [:]
    var frameOf: [Int: CGRect] = [:]
    var images: [Int32: HaejoLiveScroll.ProcessImage] = [:]
    /// The walk's own read of a node lists these children instead.
    var walkKids: [Int: [Int]] = [:]
    var failWrapper: Set<Int> = []
    /// Called on every wrapper read: (node, how many times it was read, the read).
    var wrapperHook: ((World, Int, Int, inout HaejoLiveScroll.WrapperRead<Int>) -> Void)? = nil
    var imageHook: ((Int32, Int, HaejoLiveScroll.ProcessImage?) -> HaejoLiveScroll.ProcessImage?)? = nil
    var wrapperReads: [Int: Int] = [:]
    var imageCalls = 0
    var firstWrapperMessage = 0

    func parent(of node: Int) -> Int? {
        if let forced = parentOverride[node] { return forced }
        return kids.indices.first { (kids[$0] ?? []).contains(node) }
    }
    func axWindow(of node: Int) -> Int? {
        if let forced = windowOverride[node] { return forced }
        return role[node] == "AXApplication" ? nil : 0
    }
    var wrapperReader: HaejoLiveScroll.WrapperReader<Int> {
        HaejoLiveScroll.WrapperReader<Int>(
            image: { pid in
                self.imageCalls += 1
                let image = self.images[pid]
                return self.imageHook.map { $0(pid, self.imageCalls, image) } ?? image
            },
            read: { node, timeout in
                precondition(timeout > 0 && timeout <= HaejoLiveReader.messagingTimeout)
                if self.firstWrapperMessage == 0 { self.firstWrapperMessage = self.reads + 1 }
                self.message()
                self.wrapperReads[node, default: 0] += 1
                if self.failWrapper.contains(node) { return nil }
                let children: HaejoLiveScroll.StructureChildren<Int> = self.kids[node].map { .list($0) } ?? .leaf
                let top: Int? = self.topOverride[node] ?? self.axWindow(of: node)
                var read = HaejoLiveScroll.WrapperRead<Int>(
                    role: self.role[node], parent: self.parent(of: node), window: self.axWindow(of: node),
                    topLevel: top, frame: self.frameOf[node], children: children)
                self.wrapperHook?(self, node, self.wrapperReads[node]!, &read)
                return read
            })
    }

    @discardableResult
    func add(_ r: String, parent: Int?, pid: Int32 = 42) -> Int {
        role.append(r); kids.append(r == "AXStaticText" ? nil : []); owner.append(pid)
        let id = role.count - 1
        if let parent { kids[parent] = (kids[parent] ?? []) + [id] }
        return id
    }
    func message() {
        if stopSeen { readsAfterStop += 1 }
        reads += 1; t += cost
        if reads >= lateAfterReads { t += 1_000 }
        if reads == changeAfterReads, let change { change(self) }
    }
    var reader: HaejoLiveScroll.StructureReader<Int> {
        HaejoLiveScroll.StructureReader<Int>(
            read: { node, timeout in
                precondition(timeout > 0 && timeout <= HaejoLiveReader.messagingTimeout)
                self.message()
                self.readOrder.append(node)
                var role: String? = self.failRole.contains(node) ? nil : self.role[node]
                if self.emptyRole.contains(node) { role = "" }
                if self.failKids.contains(node) { return HaejoLiveScroll.StructureRead(role: role, children: .failed) }
                if let forced = self.walkKids[node] { return HaejoLiveScroll.StructureRead(role: role, children: .list(forced)) }
                guard let list = self.kids[node] else { return HaejoLiveScroll.StructureRead(role: role, children: .leaf) }
                return HaejoLiveScroll.StructureRead(role: role, children: .list(list))
            },
            count: { node, timeout in
                precondition(timeout > 0 && timeout <= HaejoLiveReader.messagingTimeout)
                self.message(); self.counts += 1
                let n = self.kids[node]?.count ?? 0
                return self.miscount.contains(node) ? n + 1 : n
            },
            owner: { self.owner[$0] },
            wrapper: useWrapper ? wrapperReader : nil,
            key: { $0 % 4_093 },
            same: { $0 == $1 })
    }
    func run(deadline: Double = HaejoLiveScroll.structureSeconds, pid runPID: Int32 = pid) -> HaejoLiveScroll.Structure<Int> {
        HaejoLiveScroll.collect(window: 0, pid: runPID, reader: reader, now: { self.t }, deadline: deadline,
                                stopped: {
                                    let s = self.reads >= self.stopAfterReads
                                    if s { self.stopSeen = true }
                                    return s
                                })
    }
}

/// A Safari-like window: toolbar, tab bar, then the main scroll area holding
/// a web area whose page has `nodes` more nodes, a spine `depth` deep, groups
/// of `fan` children in a branching-8 tree, and a last button on the window.
func safari(nodes: Int, depth: Int, fan: Int, tabs: Int = 90) -> (World, main: Int, deep: Int, page: Int) {
    let w = World()
    let window = w.add("AXWindow", parent: nil)
    let toolbar = w.add("AXToolbar", parent: window)
    for _ in 0..<12 { w.add("AXButton", parent: toolbar) }
    let tabGroup = w.add("AXTabGroup", parent: window)
    for _ in 0..<tabs { w.add("AXRadioButton", parent: tabGroup) }
    let split = w.add("AXSplitGroup", parent: window)
    let holder = w.add("AXGroup", parent: split)
    let main = w.add("AXScrollArea", parent: holder)
    let page = w.add("AXWebArea", parent: main)
    w.add("AXScrollBar", parent: main)
    var spine = page
    for _ in 0..<depth { spine = w.add("AXGroup", parent: spine) }
    let deep = spine
    var placed = depth
    var groups: [Int] = []
    while placed < nodes {
        let parent = groups.isEmpty ? page : groups[(groups.count - 1) / 8]
        let group = w.add("AXGroup", parent: parent)
        placed += 1
        var k = 0
        while k < fan && placed < nodes {
            w.add(k % 3 == 0 ? "AXLink" : "AXStaticText", parent: group)
            placed += 1; k += 1
        }
        groups.append(group)
    }
    w.add("AXButton", parent: window)
    return (w, main, deep, page)
}

/// The first group holding at least `n` children.
func wide(_ w: World, _ n: Int) -> Int {
    w.kids.indices.first { w.role[$0] == "AXGroup" && (w.kids[$0]?.count ?? 0) >= n }!
}

/// Leaves added under `parent` until the window holds exactly `total` nodes.
func pad(_ w: World, to total: Int, under parent: Int) {
    while w.role.count < total { w.add("AXStaticText", parent: parent) }
}

func code(_ outcome: HaejoLiveScroll.StructureOutcome) -> String {
    switch outcome {
    case .complete: return "complete"
    case .truncated(let why): return "truncated:" + why
    case .unreadable(let why): return "unreadable:" + why
    case .late: return "late"
    case .stopped: return "stopped"
    }
}

var cases: [String: [String: Any]] = [:]
func record(_ name: String, _ r: HaejoLiveScroll.Structure<Int>, _ w: World, _ extra: [String: Any] = [:]) {
    var line: [String: Any] = ["outcome": code(r.outcome), "areas": r.areas, "nodes": r.nodes, "reads": r.reads,
                               "messages": w.reads, "counts": w.counts, "simulated_ms": Int((w.t * 1000).rounded()),
                               "reads_after_stop": w.readsAfterStop, "total": w.role.count]
    for (k, v) in extra { line[k] = v }
    cases[name] = line
}

// MARK: - The prototype's scenarios, on the production walk

// Large, deep, wide page: complete, one area.
do {
    let (w, main, _, _) = safari(nodes: 12_000, depth: 60, fan: 1_000)
    record("large_page", w.run(), w, ["main": main])
}
// Groups of 40 children, 30,000 nodes.
do {
    let (w, main, _, _) = safari(nodes: 30_000, depth: 40, fan: 40)
    record("wide_40", w.run(), w, ["main": main])
}
// A nested large area at the bottom of the deepest spine: found.
do {
    let (w, main, deep, _) = safari(nodes: 12_000, depth: 120, fan: 500)
    let inner = w.add("AXScrollArea", parent: deep)
    record("nested_deep", w.run(), w, ["main": main, "inner": inner])
}
// A peer area as the window's very last child, after the whole page.
do {
    let (w, main, _, _) = safari(nodes: 12_000, depth: 30, fan: 1_000)
    let peer = w.add("AXScrollArea", parent: 0)
    record("peer_last", w.run(), w, ["main": main, "peer": peer])
}
// A sheet with its own area, the last child of a 1000-child group.
do {
    let (w, main, _, _) = safari(nodes: 6_000, depth: 30, fan: 1_000)
    let sheet = w.add("AXSheet", parent: wide(w, 1_000))
    let inSheet = w.add("AXScrollArea", parent: sheet)
    record("sheet_last_sibling", w.run(), w, ["main": main, "inner": inSheet])
}
// A role that does not answer, or answers empty, in the middle.
do {
    let (w, _, _, _) = safari(nodes: 12_000, depth: 30, fan: 300)
    w.failRole.insert(7_000)
    record("role_missing_mid", w.run(), w)
    let (w2, _, _, _) = safari(nodes: 12_000, depth: 30, fan: 300)
    w2.emptyRole.insert(7_000)
    record("role_empty_mid", w2.run(), w2)
}
// A child list that fails (transport or type), and one unsupported (a leaf).
do {
    let (w, _, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    w.failKids.insert(2_500)
    record("children_failed", w.run(), w)
    let (w2, main, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    w2.kids[2_500] = nil
    w2.kids[2_499] = nil
    record("children_unsupported_leaf", w2.run(), w2, ["main": main])
}
// A long list whose count disagrees with what was listed; the count's threshold.
do {
    let (w, _, _, _) = safari(nodes: 6_000, depth: 30, fan: 1_000)
    w.miscount.insert(wide(w, 1_000))
    record("cardinality", w.run(), w)
    for n in [255, 256] {
        let w = World()
        let window = w.add("AXWindow", parent: nil)
        let group = w.add("AXGroup", parent: window)
        for _ in 0..<n { w.add("AXStaticText", parent: group) }
        record("count_check_\(n)", w.run(), w)
    }
}
// Caps: the node cap exactly and one past, depth exactly and one past,
// children exactly and one past, areas exactly and one past.
do {
    let (w, _, _, page) = safari(nodes: 39_000, depth: 20, fan: 200)
    pad(w, to: HaejoLiveScroll.structureNodes, under: page)
    record("node_cap_exact", w.run(deadline: 1e9), w)
    let (w2, _, _, page2) = safari(nodes: 39_000, depth: 20, fan: 200)
    pad(w2, to: HaejoLiveScroll.structureNodes + 1, under: page2)
    record("node_cap_past", w2.run(deadline: 1e9), w2)
}
do {
    // window 0 > split 1 > holder 2 > main 3 > page 4 > the spine: its last at
    // 4 + depth, an area under it one deeper.
    let (w, _, deep, _) = safari(nodes: 2_000, depth: HaejoLiveScroll.structureDepth - 5, fan: 50)
    let below = w.add("AXScrollArea", parent: deep)
    record("depth_exact", w.run(), w, ["deep_area": below])
    let (w2, _, deep2, _) = safari(nodes: 2_000, depth: HaejoLiveScroll.structureDepth - 4, fan: 50)
    w2.add("AXScrollArea", parent: deep2)
    record("depth_one_past", w2.run(), w2)
    let (w3, _, _, _) = safari(nodes: 2_000, depth: 170, fan: 50)
    record("depth_past", w3.run(), w3)
}
do {
    for (name, n) in [("children_exact", HaejoLiveScroll.structureChildren),
                      ("children_past", HaejoLiveScroll.structureChildren + 1)] {
        let (w, _, _, page) = safari(nodes: 500, depth: 10, fan: 50)
        let group = w.add("AXGroup", parent: page)
        for _ in 0..<n { w.add("AXStaticText", parent: group) }
        let area = w.add("AXScrollArea", parent: 0)
        record(name, w.run(), w, ["group_children": w.kids[group]!.count, "peer": area])
    }
}
do {
    let (w, _, _, page) = safari(nodes: 1_000, depth: 10, fan: 50)
    for _ in 0..<(HaejoLiveScroll.structureAreas - 1) { w.add("AXScrollArea", parent: page) }
    record("areas_exact", w.run(), w)
    let (w2, _, _, page2) = safari(nodes: 1_000, depth: 10, fan: 50)
    for _ in 0..<HaejoLiveScroll.structureAreas { w2.add("AXScrollArea", parent: page2) }
    record("areas_past", w2.run(), w2)
}
// The deadline falls on the very last read (the window read again).
do {
    let (w, _, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    let needed = w.run().reads
    let (w2, _, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    w2.lateAfterReads = needed
    record("late_on_last", w2.run(), w2, ["reads_needed": needed])
    let (w3, _, _, _) = safari(nodes: 100, depth: 5, fan: 10)
    record("late_before_start", w3.run(deadline: -1), w3)
}
// A stop in the middle, and before the start: nothing read after it.
do {
    let (w, _, _, _) = safari(nodes: 12_000, depth: 30, fan: 300)
    w.stopAfterReads = 5_000
    record("stop_mid", w.run(), w)
    let (w2, _, _, _) = safari(nodes: 100, depth: 5, fan: 10)
    w2.stopAfterReads = 0
    record("stop_before_start", w2.run(), w2)
    let (w3, _, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    w3.stopAfterReads = w3.role.count + 1
    record("stop_at_last_read", w3.run(), w3)
}
// Another process: a node in the page, the root itself, a node whose owner
// cannot be read, and an impossible pid.
do {
    let (w, _, _, page) = safari(nodes: 3_000, depth: 30, fan: 100)
    w.owner[w.kids[page]!.last!] = 77
    record("foreign_process", w.run(), w)
    let (w2, _, _, _) = safari(nodes: 100, depth: 5, fan: 10)
    w2.owner[0] = 77
    record("foreign_root", w2.run(), w2)
    let (w3, _, _, page3) = safari(nodes: 100, depth: 5, fan: 10)
    w3.owner[w3.kids[page3]!.first!] = nil
    record("owner_unknown", w3.run(), w3)
    let (w4, _, _, _) = safari(nodes: 100, depth: 5, fan: 10)
    record("pid_zero", w4.run(pid: 0), w4)
}
// A cycle and a node listed twice: each read once, the walk ends.
do {
    let (w, main, deep, page) = safari(nodes: 3_000, depth: 30, fan: 100)
    w.kids[deep] = (w.kids[deep] ?? []) + [page, main, 0]
    let shared = w.kids[page]!.first!
    w.kids[w.kids[page]!.last!] = (w.kids[w.kids[page]!.last!] ?? []) + [shared]
    let r = w.run()
    let order = w.readOrder.dropLast()
    record("cycle_and_shared", r, w, ["main": main, "distinct_reads": Set(order).count, "node_reads": order.count])
}
// A root that is not a window.
do {
    let (w, _, _, _) = safari(nodes: 100, depth: 5, fan: 10)
    w.role[0] = "AXSheet"
    record("root_not_window", w.run(), w)
}
// The window's own children change while the walk runs: a new area at the top.
do {
    let (w, _, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    w.changeAfterReads = 1_000
    w.change = { $0.add("AXScrollArea", parent: 0) }
    record("root_changed", w.run(), w)
    let (w2, _, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    w2.changeAfterReads = 1_000
    w2.change = { $0.kids[0] = Array(($0.kids[0] ?? []).reversed()) }
    record("root_reordered", w2.run(), w2)
    let (w3, _, _, _) = safari(nodes: 3_000, depth: 30, fan: 100)
    w3.changeAfterReads = w3.role.count
    w3.change = { $0.failKids.insert(0) }
    record("root_reread_failed", w3.run(), w3)
}
// Cost: 40,000 nodes at 50 µs and at 200 µs a message against 2 s.
do {
    let (w, _, _, _) = safari(nodes: 39_000, depth: 60, fan: 200)
    record("cost_50us", w.run(), w)
    let (w2, _, _, _) = safari(nodes: 39_000, depth: 60, fan: 200)
    w2.cost = 0.000_2
    record("cost_200us", w2.run(), w2)
}
// The walk's own overhead: wall time for 40,000 nodes, no simulated cost.
do {
    let (w, _, _, _) = safari(nodes: 39_000, depth: 60, fan: 1_000)
    w.cost = 0
    let started = DispatchTime.now().uptimeNanoseconds
    let r = w.run()
    let ms = Double(DispatchTime.now().uptimeNanoseconds &- started) / 1e6
    record("overhead_wall", r, w, ["wall_ms": Int(ms.rounded())])
}
// Document order: the first child is read first.
do {
    let w = World()
    let window = w.add("AXWindow", parent: nil)
    let a = w.add("AXScrollArea", parent: window)
    let a1 = w.add("AXGroup", parent: a)
    let b = w.add("AXScrollArea", parent: window)
    let a2 = w.add("AXScrollArea", parent: a1)
    let r = w.run()
    record("document_order", r, w, ["read_order": w.readOrder, "expected_areas": [a, a2, b]])
}

// MARK: - Safari's one WebKit wrapper (macOS 27)

typealias Image = HaejoLiveScroll.ProcessImage
let webPID: Int32 = 77
let safariImage = Image(path: HaejoLiveScroll.safariImage, real: HaejoLiveScroll.safariImage, bundle: "com.apple.Safari")
let webImage = Image(path: HaejoLiveScroll.webContentImage, real: HaejoLiveScroll.webContentReal)
let windowFrame = CGRect(x: 100, y: 80, width: 1200, height: 800)

struct WebKitTree {
    var w: World
    var app: Int, split: Int, tab: Int, holder: Int, group: Int, area: Int, web: Int, bar: Int
}

/// Safari's window as macOS 27 lists it: toolbar, then split group > tab
/// group > Safari's group > WebContent's group > Safari's scroll area holding
/// its web area (a page of `page` nodes) and its bar, then a last button.
func webKit(page: Int = 300) -> WebKitTree {
    let w = World()
    w.useWrapper = true
    let window = w.add("AXWindow", parent: nil)
    let toolbar = w.add("AXToolbar", parent: window)
    for _ in 0..<6 { w.add("AXButton", parent: toolbar) }
    let split = w.add("AXSplitGroup", parent: window)
    let tab = w.add("AXTabGroup", parent: split)
    let holder = w.add("AXGroup", parent: tab)
    let group = w.add("AXGroup", parent: holder, pid: webPID)
    let area = w.add("AXScrollArea", parent: group)
    let web = w.add("AXWebArea", parent: area)
    let bar = w.add("AXScrollBar", parent: area)
    // A branching-8 tree of groups, three texts each.
    var groups: [Int] = []
    for i in 0..<page {
        if i % 4 == 0 {
            groups.append(w.add("AXGroup", parent: groups.isEmpty ? web : groups[(groups.count - 1) / 8]))
        } else {
            w.add("AXStaticText", parent: groups.last ?? web)
        }
    }
    w.add("AXButton", parent: window)
    let app = w.add("AXApplication", parent: nil)
    w.parentOverride[window] = app
    w.frameOf[window] = windowFrame
    w.frameOf[group] = windowFrame
    w.frameOf[area] = windowFrame
    w.images = [pid: safariImage, webPID: webImage]
    return WebKitTree(w: w, app: app, split: split, tab: tab, holder: holder, group: group, area: area, web: web, bar: bar)
}

func wrapperCase(_ name: String, _ t: WebKitTree, deadline: Double = HaejoLiveScroll.structureSeconds) {
    let r = t.w.run(deadline: deadline)
    record(name, r, t.w, ["area": t.area, "group": t.group,
                          "wrapper_reads": t.w.wrapperReads.values.reduce(0, +),
                          "group_reads": t.w.wrapperReads[t.group] ?? 0, "image_calls": t.w.imageCalls,
                          "first_wrapper_message": t.w.firstWrapperMessage])
}

/// The decision on the images alone, both ways.
do {
    var images: [String: Bool] = [:]
    images["safari_exact"] = HaejoLiveScroll.isSafari(safariImage)
    images["safari_no_bundle"] = HaejoLiveScroll.isSafari(Image(path: safariImage.path, real: safariImage.real))
    images["safari_other_bundle"] = HaejoLiveScroll.isSafari(Image(path: safariImage.path, real: safariImage.real,
                                                                   bundle: "com.apple.SafariTechnologyPreview"))
    images["safari_applications_path"] = HaejoLiveScroll.isSafari(Image(path: "/Applications/Safari.app/Contents/MacOS/Safari",
                                                                        real: safariImage.real, bundle: "com.apple.Safari"))
    images["safari_other_real"] = HaejoLiveScroll.isSafari(Image(path: safariImage.path, real: "/tmp/Safari",
                                                                 bundle: "com.apple.Safari"))
    images["safari_nil"] = HaejoLiveScroll.isSafari(nil)
    images["web_canonical"] = HaejoLiveScroll.isWebContent(webImage)
    images["web_real_path"] = HaejoLiveScroll.isWebContent(Image(path: HaejoLiveScroll.webContentReal,
                                                                 real: HaejoLiveScroll.webContentReal))
    images["web_unresolved"] = HaejoLiveScroll.isWebContent(Image(path: HaejoLiveScroll.webContentImage, real: nil))
    images["web_other_real"] = HaejoLiveScroll.isWebContent(Image(path: HaejoLiveScroll.webContentImage,
                                                                  real: "/tmp/com.apple.WebKit.WebContent"))
    images["web_copied"] = HaejoLiveScroll.isWebContent(Image(path: "/tmp/com.apple.WebKit.WebContent",
                                                              real: HaejoLiveScroll.webContentReal))
    images["web_networking"] = HaejoLiveScroll.isWebContent(Image(
        path: "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.Networking.xpc/Contents/MacOS/com.apple.WebKit.Networking",
        real: "/System/Volumes/Preboot/Cryptexes/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.Networking.xpc/Contents/MacOS/com.apple.WebKit.Networking"))
    let incoming = HaejoLiveScroll.webContentIncomingReal
    images["web_versioned"] = HaejoLiveScroll.isWebContent(Image(path: HaejoLiveScroll.webContentVersionedImage,
                                                                 real: HaejoLiveScroll.webContentReal))
    images["web_incoming"] = HaejoLiveScroll.isWebContent(Image(path: incoming, real: incoming))
    // Spoofs: pairs mixed across, unresolved, other cryptex names, suffixes.
    images["web_incoming_unresolved"] = HaejoLiveScroll.isWebContent(Image(path: incoming, real: nil))
    images["web_incoming_path_os_real"] = HaejoLiveScroll.isWebContent(Image(path: incoming,
                                                                             real: HaejoLiveScroll.webContentReal))
    images["web_os_path_incoming_real"] = HaejoLiveScroll.isWebContent(Image(path: HaejoLiveScroll.webContentReal,
                                                                             real: incoming))
    images["web_canonical_incoming_real"] = HaejoLiveScroll.isWebContent(Image(path: HaejoLiveScroll.webContentImage,
                                                                               real: incoming))
    images["web_versioned_incoming_real"] = HaejoLiveScroll.isWebContent(Image(
        path: HaejoLiveScroll.webContentVersionedImage, real: incoming))
    images["web_versioned_unresolved"] = HaejoLiveScroll.isWebContent(Image(
        path: HaejoLiveScroll.webContentVersionedImage, real: nil))
    images["web_versioned_self_real"] = HaejoLiveScroll.isWebContent(Image(
        path: HaejoLiveScroll.webContentVersionedImage, real: HaejoLiveScroll.webContentVersionedImage))
    images["web_canonical_self_real"] = HaejoLiveScroll.isWebContent(Image(
        path: HaejoLiveScroll.webContentImage, real: HaejoLiveScroll.webContentImage))
    let staged = "/System/Volumes/Preboot/Cryptexes/Staged/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"
    images["web_other_cryptex"] = HaejoLiveScroll.isWebContent(Image(path: staged, real: staged))
    let tmpIncoming = "/tmp" + incoming
    images["web_incoming_prefixed"] = HaejoLiveScroll.isWebContent(Image(path: tmpIncoming, real: tmpIncoming))
    images["web_incoming_suffixed"] = HaejoLiveScroll.isWebContent(Image(path: incoming + ".copy",
                                                                         real: incoming + ".copy"))
    images["web_incoming_traversal"] = HaejoLiveScroll.isWebContent(Image(
        path: "/System/Volumes/Preboot/Cryptexes/Incoming/OS/../OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent",
        real: incoming))
    images["web_incoming_networking"] = HaejoLiveScroll.isWebContent(Image(
        path: "/System/Volumes/Preboot/Cryptexes/Incoming/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.Networking.xpc/Contents/MacOS/com.apple.WebKit.Networking",
        real: "/System/Volumes/Preboot/Cryptexes/Incoming/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.Networking.xpc/Contents/MacOS/com.apple.WebKit.Networking"))
    images["safari_incoming_web"] = HaejoLiveScroll.isSafari(Image(path: incoming, real: incoming,
                                                                   bundle: HaejoLiveScroll.safariBundle))
    images["web_is_safari"] = HaejoLiveScroll.isWebContent(safariImage)
    images["safari_is_web"] = HaejoLiveScroll.isSafari(webImage)
    images["web_nil"] = HaejoLiveScroll.isWebContent(nil)
    put("images", images)
}

// Positive: the verified wrapper is walked through; its child is the one area.
do {
    wrapperCase("webkit_wrapper", webKit())
    let t = webKit()
    t.w.images[webPID] = Image(path: HaejoLiveScroll.webContentReal, real: HaejoLiveScroll.webContentReal)
    wrapperCase("webkit_wrapper_kernel_real_path", t)
    let incomingTree = webKit()
    incomingTree.w.images[webPID] = Image(path: HaejoLiveScroll.webContentIncomingReal,
                                          real: HaejoLiveScroll.webContentIncomingReal)
    wrapperCase("webkit_wrapper_incoming_cryptex", incomingTree)
    // A large page under the wrapper: still read whole.
    wrapperCase("webkit_wrapper_large_page", webKit(page: 20_000))
    // The wrapper reader present, no wrapper in the tree: nothing changes.
    let (w, main, _, _) = safari(nodes: 12_000, depth: 60, fan: 1_000)
    w.useWrapper = true
    w.images = [pid: safariImage, webPID: webImage]
    record("plain_safari_with_wrapper_reader", w.run(), w,
           ["main": main, "wrapper_reads": w.wrapperReads.values.reduce(0, +), "image_calls": w.imageCalls])
}

// Negatives: each one change from the positive tree.
do {
    func neg(_ name: String, _ change: (WebKitTree) -> Void) {
        let t = webKit()
        change(t)
        wrapperCase(name, t)
    }
    // No verifier: another process, as always.
    neg("wrapper_reader_absent") { $0.w.useWrapper = false }
    // Identities.
    neg("target_not_safari") { $0.w.images[pid] = Image(path: "/Applications/Other.app/Contents/MacOS/Other",
                                                        real: "/Applications/Other.app/Contents/MacOS/Other") }
    neg("target_safari_bundle_missing") { $0.w.images[pid] = Image(path: safariImage.path, real: safariImage.real) }
    neg("target_image_unreadable") { $0.w.images[pid] = nil }
    neg("foreign_not_webcontent") { $0.w.images[webPID] = Image(path: "/tmp/x", real: "/tmp/x") }
    neg("foreign_webcontent_copied") { $0.w.images[webPID] = Image(path: "/tmp/com.apple.WebKit.WebContent",
                                                                   real: "/tmp/com.apple.WebKit.WebContent") }
    neg("foreign_incoming_path_os_real") { $0.w.images[webPID] = Image(path: HaejoLiveScroll.webContentIncomingReal,
                                                                       real: HaejoLiveScroll.webContentReal) }
    neg("foreign_incoming_unresolved") { $0.w.images[webPID] = Image(path: HaejoLiveScroll.webContentIncomingReal,
                                                                     real: nil) }
    neg("foreign_image_unreadable") { $0.w.images[webPID] = nil }
    neg("foreign_is_safari_image") { $0.w.images[webPID] = safariImage }
    neg("group_owner_unknown") { $0.w.owner[$0.group] = nil }
    neg("image_changes_on_recheck") { t in
        t.w.imageHook = { p, calls, image in p == webPID && calls > 2 ? Image(path: "/tmp/x", real: "/tmp/x") : image }
    }
    // Place: one level deeper, one level shallower, a shifted chain.
    neg("wrapper_one_deeper") { t in
        let extra = t.w.add("AXGroup", parent: t.holder)
        t.w.kids[t.holder] = [extra]
        t.w.kids[extra] = [t.group]
    }
    neg("wrapper_one_shallower") { t in
        t.w.kids[t.tab] = [t.group]
        t.w.kids[t.holder] = []
    }
    neg("lineage_tab_is_group") { $0.w.role[$0.tab] = "AXGroup" }
    neg("lineage_split_is_group") { $0.w.role[$0.split] = "AXGroup" }
    neg("lineage_holder_is_sheet") { $0.w.role[$0.holder] = "AXSheet" }
    neg("lineage_holder_is_scroll_area") { $0.w.role[$0.holder] = "AXScrollArea" }
    neg("lineage_tab_foreign") { $0.w.owner[$0.tab] = webPID }
    neg("lineage_parent_mismatch") { $0.w.parentOverride[$0.tab] = $0.w.add("AXGroup", parent: nil) }
    neg("window_parent_not_application") { $0.w.role[$0.app] = "AXGroup" }
    neg("window_parent_foreign") { $0.w.owner[$0.app] = webPID }
    neg("window_parent_missing") { $0.w.parentOverride[0] = .some(nil) }
    neg("window_frame_unreadable") { $0.w.frameOf[0] = nil }
    // The group itself.
    neg("group_is_scroll_area") { $0.w.role[$0.group] = "AXScrollArea" }
    neg("group_is_web_area") { $0.w.role[$0.group] = "AXWebArea" }
    neg("group_parent_mismatch") { $0.w.parentOverride[$0.group] = $0.tab }
    neg("group_window_mismatch") { $0.w.windowOverride[$0.group] = $0.app }
    neg("group_window_missing") { $0.w.windowOverride[$0.group] = .some(nil) }
    neg("group_top_level_mismatch") { $0.w.topOverride[$0.group] = $0.holder }
    neg("group_frame_shifted") { $0.w.frameOf[$0.group] = windowFrame.offsetBy(dx: 1, dy: 0) }
    neg("group_frame_smaller") { $0.w.frameOf[$0.group] = windowFrame.insetBy(dx: 0, dy: 1) }
    neg("group_frame_unreadable") { $0.w.frameOf[$0.group] = nil }
    neg("group_two_children") { $0.w.add("AXGroup", parent: $0.group) }
    neg("group_no_children") { $0.w.kids[$0.group] = [] }
    neg("group_read_fails") { $0.w.failWrapper.insert($0.group) }
    neg("group_walk_read_other_child") { t in t.w.walkKids[t.group] = [t.web] }
    neg("group_walk_read_two_children") { t in t.w.walkKids[t.group] = [t.area, t.web] }
    // Its child.
    neg("child_foreign") { $0.w.owner[$0.area] = webPID }
    neg("child_is_group") { $0.w.role[$0.area] = "AXGroup" }
    neg("child_parent_mismatch") { $0.w.parentOverride[$0.area] = $0.holder }
    neg("child_window_mismatch") { $0.w.windowOverride[$0.area] = $0.app }
    neg("child_extra_horizontal_bar") { $0.w.add("AXScrollBar", parent: $0.area) }
    neg("child_two_web_areas") { $0.w.role[$0.bar] = "AXWebArea" }
    neg("child_no_bar") { t in t.w.kids[t.area] = [t.web] }
    neg("child_web_area_foreign") { $0.w.owner[$0.web] = webPID }
    neg("child_bar_foreign") { $0.w.owner[$0.bar] = webPID }
    neg("child_bar_parent_mismatch") { $0.w.parentOverride[$0.bar] = $0.group }
    neg("child_is_the_window") { t in
        t.w.kids[t.group] = [0]
    }
    // Re-reads: the same children, then everything again at the end.
    neg("group_children_change_on_reread") { t in
        let other = t.w.add("AXScrollArea", parent: nil)
        t.w.wrapperHook = { _, node, count, read in
            if node == t.group && count == 2 { read.children = .list([other]) }
        }
    }
    neg("child_children_reordered_on_reread") { t in
        t.w.wrapperHook = { _, node, count, read in
            if node == t.area && count == 2 { read.children = .list([t.bar, t.web]) }
        }
    }
    neg("group_frame_moves_before_end") { t in
        t.w.wrapperHook = { _, node, count, read in
            if node == t.group && count >= 3 { read.frame = windowFrame.offsetBy(dx: 0, dy: 40) }
        }
    }
    neg("group_child_changes_before_end") { t in
        let other = t.w.add("AXScrollArea", parent: nil)
        t.w.wrapperHook = { _, node, count, read in
            if node == t.group && count >= 3 { read.children = .list([other]) }
        }
    }
    // Anything else of another process stays blocked.
    neg("second_wrapper") { t in
        let tab2 = t.w.add("AXTabGroup", parent: t.split)
        let holder2 = t.w.add("AXGroup", parent: tab2)
        let group2 = t.w.add("AXGroup", parent: holder2, pid: webPID)
        let area2 = t.w.add("AXScrollArea", parent: group2)
        t.w.add("AXWebArea", parent: area2)
        t.w.add("AXScrollBar", parent: area2)
        t.w.frameOf[group2] = windowFrame
    }
    neg("foreign_under_child") { t in t.w.owner[t.w.kids[t.web]!.first!] = webPID }
    neg("foreign_in_page_deep") { t in t.w.owner[t.w.role.count - 3] = webPID }
    neg("foreign_toolbar_button") { t in t.w.owner[t.w.kids[t.w.kids[0]![0]]![0]] = webPID }
    neg("foreign_other_process_same_place") { t in
        t.w.owner[t.group] = 88
        t.w.owner[t.area] = pid
        t.w.images[88] = Image(path: "/tmp/x", real: "/tmp/x")
    }
}

// Time and stops inside the verification and at the end check.
do {
    let probe = webKit()
    _ = probe.w.run()
    let first = probe.w.firstWrapperMessage
    let total = probe.w.reads
    let t1 = webKit(); t1.w.stopAfterReads = first + 2
    wrapperCase("stop_in_verification", t1)
    let t2 = webKit(); t2.w.lateAfterReads = first + 2
    wrapperCase("late_in_verification", t2)
    let t3 = webKit(); t3.w.stopAfterReads = total - 1
    wrapperCase("stop_in_end_check", t3)
    let t4 = webKit(); t4.w.lateAfterReads = total
    wrapperCase("late_on_end_check", t4)
    put("webkit_timing", ["first": first, "total": total])
}
put("cases", cases)

// MARK: - The walk's areas into the observation (production `observe`)

/// The scroll judgement after the walk, as `liveScrollSnapshot` feeds it: the
/// walk's areas only, indices 0..<n, nil for anything but a whole walk.
func judge(_ w: World, frames: [Int: CGRect]) -> [String: Any] {
    let structure = w.run()
    let published = structure.outcome == .complete ? structure.areas : []
    var lookups = 0, areaReads = 0
    let window = CGRect(x: 0, y: 0, width: 800, height: 600)
    let ancestry = HaejoLiveAncestry.Reader<Int>(
        step: { _, _ in (nil, .failed) }, isWindow: { $0 == 0 }, same: { $0 == $1 }, identity: { $0 },
        page: { _, _ in nil }, frame: { _, _ in nil })
    let reader = HaejoLiveScroll.Reader<Int>(
        ancestry: ancestry,
        area: { node, _ in areaReads += 1; return (w.role[node], frames[node]) },
        children: { _, _ in nil }, bar: { _, _ in HaejoLiveScroll.BarRead() }, owner: { _ in pid },
        hit: { _, _ in nil }, appHit: nil)
    let read = HaejoLiveScroll.observe(areas: structure.outcome == .complete ? Array(published.indices) : nil,
                                       count: published.count, foreground: true,
                                       node: { lookups += 1; return published[$0] }, window: window, pid: pid,
                                       reader: reader, now: { 0 }, deadline: 2, stopped: { false })
    return ["walk": code(structure.outcome), "status": read.status.rawValue, "lookups": lookups, "area_reads": areaReads]
}
do {
    let big = CGRect(x: 0, y: 0, width: 800, height: 600)
    let side = CGRect(x: 0, y: 0, width: 150, height: 600)
    var judged: [String: Any] = [:]
    // A second main area past the node cap: the walk is cut, nothing is judged ready.
    let (w, main, _, page) = safari(nodes: 39_000, depth: 20, fan: 200)
    w.cost = 0
    pad(w, to: HaejoLiveScroll.structureNodes + 5, under: page)
    let late = w.add("AXScrollArea", parent: 0)
    judged["oversized_new_scroll_cut"] = judge(w, frames: [main: big, late: big])
    // The same second area found by a whole walk: two main areas.
    let (w2, main2, _, _) = safari(nodes: 12_000, depth: 20, fan: 200)
    let peer2 = w2.add("AXScrollArea", parent: 0)
    judged["second_main_found"] = judge(w2, frames: [main2: big, peer2: big])
    // A second area that appears at the top mid-walk: the walk is not whole.
    let (w3, main3, _, _) = safari(nodes: 12_000, depth: 20, fan: 200)
    w3.changeAfterReads = 2_000
    w3.change = { $0.add("AXScrollArea", parent: 0) }
    judged["new_scroll_mid_walk"] = judge(w3, frames: [main3: big])
    // A deep nested large area under the main one: found, so never one main.
    let (w4, main4, deep4, _) = safari(nodes: 12_000, depth: 150, fan: 200)
    let inner4 = w4.add("AXScrollArea", parent: deep4)
    judged["nested_large_deep"] = judge(w4, frames: [main4: big, inner4: big])
    // A sidebar area beside the main one: minor, then the main one examined.
    let (w5, main5, _, _) = safari(nodes: 1_000, depth: 10, fan: 50)
    let side5 = w5.add("AXScrollArea", parent: 0)
    judged["main_and_sidebar"] = judge(w5, frames: [main5: big, side5: side])
    // No area at all.
    let w6 = World()
    let window6 = w6.add("AXWindow", parent: nil)
    w6.add("AXGroup", parent: window6)
    judged["no_area"] = judge(w6, frames: [:])
    // A stop mid-walk.
    let (w7, main7, _, _) = safari(nodes: 12_000, depth: 20, fan: 200)
    w7.stopAfterReads = 3_000
    judged["stopped_mid_walk"] = judge(w7, frames: [main7: big])
    // Safari's WebKit wrapper walked through: its child is the one area judged;
    // the wrapper itself is never an area (the same frame as the window).
    let t8 = webKit()
    judged["safari_webkit_wrapper"] = judge(t8.w, frames: [t8.area: big, t8.group: big])
    // The same tree with the wrapper's frame shifted: nothing is judged.
    let t9 = webKit()
    t9.w.frameOf[t9.group] = windowFrame.offsetBy(dx: 0, dy: 1)
    judged["safari_webkit_wrapper_shifted"] = judge(t9.w, frames: [t9.area: big])
    put("judged", judged)
}

// MARK: - Whether Safari has given its page yet (HaejoLiveWebContent)

do {
    /// AXWindow > AXSplitGroup > AXTabGroup, as macOS 27.3's Safari lists it.
    func tabs() -> (w: World, tabs: Int) {
        let w = World()
        let split = w.add("AXSplitGroup", parent: w.add("AXWindow", parent: nil))
        let tab = w.add("AXTabGroup", parent: split)
        w.add("AXButton", parent: w.add("AXGroup", parent: split))
        return (w, tab)
    }
    /// The page's path down to its web area, with `content` children in it.
    func page(_ w: World, _ tab: Int, content: Int, bar: Bool) -> Int {
        let area = w.add("AXScrollArea", parent: w.add("AXGroup", parent: w.add("AXGroup", parent: tab)))
        let web = w.add("AXWebArea", parent: area)
        for _ in 0..<content { w.add("AXStaticText", parent: web) }
        if bar { w.add("AXScrollBar", parent: area) }
        return area
    }
    func pending(_ w: World) -> Bool {
        HaejoLiveWebContent.pending(window: 0) { node in
            w.reads += 1
            if w.failRole.contains(node) || w.reads >= w.stopAfterReads { return nil }
            if w.failKids.contains(node) { return HaejoLiveScroll.StructureRead(role: w.role[node], children: .failed) }
            return HaejoLiveScroll.StructureRead(role: w.role[node], children: w.kids[node].map { .list($0) } ?? .leaf)
        }
    }
    var web: [String: Any] = [:]
    let a = tabs(); a.w.add("AXGroup", parent: a.tabs)
    web["cold_group_without_children"] = pending(a.w)
    let b = tabs(); _ = page(b.w, b.tabs, content: 0, bar: false)
    web["web_area_without_content"] = pending(b.w)
    let c = tabs(); _ = page(c.w, c.tabs, content: 63, bar: true)
    web["long_page"] = pending(c.w)
    web["long_page_reads"] = c.w.reads
    let d = tabs(); _ = page(d.w, d.tabs, content: 1, bar: false)
    web["short_page"] = pending(d.w)
    // The start page: a native scroll area and a button right in the tab group.
    let e = tabs(); e.w.add("AXList", parent: e.w.add("AXScrollArea", parent: e.tabs)); e.w.add("AXButton", parent: e.tabs)
    web["start_page"] = pending(e.w)
    let f = tabs(); let fArea = page(f.w, f.tabs, content: 3, bar: true); f.w.failRole = [fArea]
    web["unreadable_while_given"] = pending(f.w)
    // A page that is there, but one of the nodes above it does not answer.
    for (name, node) in [("unread_window", 0), ("unread_split", 1), ("unread_tabs", 2)] {
        let up = tabs(); _ = page(up.w, up.tabs, content: 3, bar: true); up.w.failRole = [node]
        web[name] = pending(up.w)
    }
    let listless = tabs(); _ = page(listless.w, listless.tabs, content: 3, bar: true); listless.w.failKids = [listless.tabs]
    web["unread_tab_children"] = pending(listless.w)
    let late = tabs(); _ = page(late.w, late.tabs, content: 3, bar: true); late.w.stopAfterReads = 1
    web["late_reads"] = pending(late.w)
    web["late_reads_count"] = late.w.reads
    let g = World(); g.add("AXGroup", parent: g.add("AXWindow", parent: nil))
    web["other_shape"] = pending(g)
    // A page group that holds several things: not the bare path to a page.
    let h = tabs(); let many = h.w.add("AXGroup", parent: h.tabs)
    h.w.add("AXGroup", parent: many); h.w.add("AXGroup", parent: many)
    web["group_with_several"] = pending(h.w)

    func wait(readyAfter: Int, stopAt: Int = .max) -> [String: Any] {
        var t = 0.0, asked = 0, left = HaejoLiveWebContent.waitSeconds
        let ready = HaejoLiveWebContent.ready(left: &left, pending: { _ in asked += 1; return asked <= readyAfter }, now: { t },
                                              stopped: { asked >= stopAt }, pause: { t += HaejoLiveWebContent.pollSeconds })
        return ["ready": ready, "asked": asked, "waited": t]
    }
    web["wait_at_once"] = wait(readyAfter: 0)
    web["wait_measured"] = wait(readyAfter: 29)
    web["wait_never"] = wait(readyAfter: .max)
    web["wait_stopped"] = wait(readyAfter: .max, stopAt: 3)
    do {
        var t = 0.0, left = HaejoLiveWebContent.waitSeconds, there = false
        func look() -> Bool {
            HaejoLiveWebContent.ready(left: &left, pending: { deadline in !there || t >= deadline }, now: { t },
                                      stopped: { false }, pause: { t += HaejoLiveWebContent.pollSeconds })
        }
        let first = look(), second = look()
        there = true
        web["wait_shared"] = ["ready": [first, second, look()], "waited": t, "left": left]
    }
    put("web_content", web)
}

let data = try! JSONSerialization.data(withJSONObject: results, options: [.sortedKeys])
FileHandle.standardOutput.write(data)
