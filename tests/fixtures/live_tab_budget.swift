// Synthetic tree for the shared walk and the observe window loop, sliced from
// helper/HaejoHelper.swift by tests/test_live_tab_budget.py. Elements are
// integers; nothing here touches accessibility, the screen or another app.
import Foundation
typealias AXUIElement = Int
let kAXRoleAttribute = "AXRole", kAXWindowRole = "AXWindow", kAXEnabledAttribute = "AXEnabled"
let kAXSelectedAttribute = "AXSelected", kAXChildrenAttribute = "AXChildren"
let maxTreeNodes = 2500, maxChildrenPerNode = 60
let interactableRoles: Set<String> = ["AXWindow", "AXButton", "AXRadioButton"]

var graph: [Int: [Int]] = [:]
var roles: [Int: String] = [:]
var names: [Int: String] = [:]
var unreadable: Set<Int> = []
var frontRoots: Set<Int> = []
var packetReads: [Int] = []
var attrReads = 0
var omissions: [[String: Int]] = []

struct ObservationNodeSnapshot {
 let node: Int
 init?(_ node: Int) {
  if rawStops > 0 { readsAfterStop += 1 }
  packetReads.append(node)
  if unreadable.contains(node) { return nil }
  self.node = node
 }
 func string(_ name: String) -> String? { name == "AXRole" ? roles[node] ?? "AXGroup" : nil }
 func value(_ name: String) -> Any? { name == "AXChildren" ? graph[node] ?? [] : nil }
 func label(role: String, quoteValues: Bool) -> String { names[node].map { "Title: " + $0 } ?? "" }
}
final class ObservationReadMetrics {
 var packetAttempts=0,packetFallbacks=0,secondaryActionReads=0
 var packetNanos:UInt64=0,secondaryActionNanos:UInt64=0
}
final class ObservationRevealScan {
 init(_ labels: [String]) {}
 var complete=true; var revealed=0
 var available: Bool { false }
 func matches(_ n: Int) -> Bool { false }
}
func str(_ el: Int, _ key: String) -> String? { attrReads += 1; return key == "AXRole" ? roles[el] ?? "AXGroup" : nil }
// The injected stop: true once `stopAfterReads` nodes were read. Counts
// every raw poll, the ones that answered true, and reads made after that.
var stopAfterReads: Int? = nil
// Or once this many attribute reads happened (a stop that arrives after the
// walks, while the window blocks are put together).
var stopAfterAttrReads: Int? = nil
var rawPolls = 0, rawStops = 0, attrAfterStop = 0, readsAfterStop = 0
func stopNow() -> Bool {
 rawPolls += 1
 let stop = (stopAfterReads.map { packetReads.count >= $0 } ?? false)
  || (stopAfterAttrReads.map { attrReads >= $0 } ?? false)
 if stop { rawStops += 1 }
 return stop
}
func liveReadStopped() -> Bool { stopNow() }
func resetCounters() {
 packetReads = []; attrReads = 0; omissions = []
 rawPolls = 0; rawStops = 0; attrAfterStop = 0; readsAfterStop = 0
}
func attr(_ el: Int, _ key: String) -> Any? {
 attrReads += 1
 if rawStops > 0 { attrAfterStop += 1 }
 if key == "AXMain" { return frontRoots.contains(el) }
 return nil
}
func label(_ el: Int, quoteValues: Bool) -> String { "" }
func secondaryActionsOf(_ el: Int) -> [String] { [] }
func windowControlElement(_ node: Int, _ key: String) -> Int? { nil }
enum ObservationOmission { case node(Int, depth: Int); case children(parent: Int, start: Int, count: Int, firstSkipped: Int, depth: Int) }
var observationOmission: ((ObservationOmission) -> Void)? = nil
var readSecondaryActions = true
var walkSeen: Set<Int>? = nil
func documentURLSyntaxPath(_ value: String) -> String? { nil }
func quotedLabelValue(_ value: String) -> String? { nil }
func observationStrictReadFailed(_ snapshot: ObservationNodeSnapshot?) -> Bool { snapshot == nil }

//__WALK__

func record(_ omission: ObservationOmission) {
 switch omission {
 case .node(let node, let depth): omissions.append(["node": node, "depth": depth])
 case .children(let parent, let start, let count, let first, let depth):
  omissions.append(["parent": parent, "start": start, "count": count, "first": first, "depth": depth])
 }
}

/// One window, walked the way observe walks its first window.
/// `rawStop` hands the walk an unlatched stop, to show the walk itself stops
/// reading once told, whatever the caller does.
func single(_ strict: Bool, rawStop: Bool = false) -> [String: Any] {
 var lines: [String] = [], elements: [Int] = [], visited = 0, truncated = false
 var deferred: [Int] = []
 walkSeen = []; resetCounters()
 observationOmission = { record($0) }
 walk(0, depth: 0, out: &lines, elements: &elements, visited: &visited, truncated: &truncated,
      deferred: { node, _ in deferred.append(node) },
      stopped: rawStop ? stopNow : nil,
      strictRead: strict ? observationStrictReadFailed : nil)
 observationOmission = nil; walkSeen = nil
 return ["lines": lines, "elements": elements, "visited": visited, "truncated": truncated,
         "packet_reads": packetReads, "attr_reads": attrReads, "omissions": omissions, "deferred": deferred,
         "raw_polls": rawPolls, "raw_stops": rawStops, "reads_after_stop": readsAfterStop,
         "attr_after_stop": attrAfterStop]
}

/// Several windows through observe's own budget loop (shares, front-first resume).
func observation(_ windows: [Int], _ strictTraversal: Bool) -> [String: Any] {
 let reveal: [String]? = nil
 resetCounters()
//__LOOP__
 var frontier = 0
 for pending in frontiers { frontier += pending.count }
 var omitted_ = 0
 for list in omitted { omitted_ += list.count }
 return ["lines": lines, "elements": elements, "visited": visited, "truncated": truncated,
         "packet_reads": packetReads, "frontier": frontier, "omitted": omitted_, "attr_reads": attrReads,
         "raw_polls": rawPolls, "raw_stops": rawStops, "reads_after_stop": readsAfterStop,
         "attr_after_stop": attrAfterStop, "focused_lines": lines.filter { $0.hasSuffix(" [focused]") }.count,
         "element_lines": lines.filter { $0.split(separator: " ").first.map { Int($0) != nil } ?? false }.count]
}

/// The same observation summarised, for many stop points.
func brief(_ row: [String: Any]) -> [String: Any] {
 var out = row
 out["lines"] = nil; out["elements"] = (row["elements"] as! [Int]).count
 out["packet_reads"] = (row["packet_reads"] as! [Int]).count
 return out
}

func tabStrip(_ count: Int, base: Int = 100) {
 // window 0 > toolbar group 1 > tab group 2 > tabs; window 0 > web area 3 > button 4
 graph = [0: [1, 3], 1: [2], 2: Array(base..<(base + count)), 3: [4]]
 roles = [0: "AXWindow", 1: "AXGroup", 2: "AXTabGroup", 3: "AXWebArea", 4: "AXButton"]
 names = [4: "Submit"]
 for (position, tab) in (base..<(base + count)).enumerated() {
  roles[tab] = "AXRadioButton"; names[tab] = "Tab \(position)"
 }
 unreadable = []
}

var out: [String: Any] = [:]
// 90 tabs; two far past the ordinary cap share one title (an ambiguity the
// walk must show, never resolve by dropping one).
tabStrip(90)
names[165] = "Docs"; names[185] = "Docs"
out["tabs90_strict"] = single(true); out["tabs90_plain"] = single(false)
// Exactly at the live cap, and one past it.
tabStrip(160); out["tabs160_strict"] = single(true)
tabStrip(161); out["tabs161_strict"] = single(true)
tabStrip(200); out["tabs200_strict"] = single(true); out["tabs200_plain"] = single(false)
// A small screen: the same reads in both modes.
tabStrip(12); out["small_strict"] = single(true); out["small_plain"] = single(false)
// Exactly the ordinary cap.
tabStrip(60); out["tabs60_strict"] = single(true); out["tabs60_plain"] = single(false)
// An unreadable tab past the ordinary cap still makes the strict walk incomplete.
tabStrip(90); unreadable = [170]
out["unreadable_strict"] = single(true)
// Deep chain under a wide parent: the depth limit still truncates.
tabStrip(90); graph[120] = [1000]
for d in 1000..<1030 { graph[d] = d < 1029 ? [d + 1] : []; names[d] = "d\(d)" }
out["deep_strict"] = single(true); out["deep_plain"] = single(false)
// Global budget: 20 groups of 150 children (3,000+ nodes) in one window.
graph = [0: Array(10..<30)]; roles = [0: "AXWindow"]; names = [:]; unreadable = []
for group in 10..<30 {
 let kids = Array((group * 1000)..<(group * 1000 + 150))
 graph[group] = kids
 for kid in kids { roles[kid] = "AXButton"; names[kid] = "b\(kid)" }
}
out["global_strict"] = single(true)
out["global_loop_strict"] = observation([0], true)
// Two windows, the front one holding 120 tabs: the loop's shares still hold.
graph = [0: [1], 1: Array(100..<220), 500: [501], 600: [601]]
roles = [0: "AXWindow", 1: "AXTabGroup", 500: "AXWindow", 600: "AXWindow", 501: "AXButton", 601: "AXButton"]
names = [501: "Other A", 601: "Other B"]
for tab in 100..<220 { roles[tab] = "AXRadioButton"; names[tab] = "Tab \(tab)" }
frontRoots = [0]
out["windows_strict"] = observation([0, 500, 600], true)
out["windows_plain"] = observation([0, 500, 600], false)

// Cancellation. A large front window (3,000+ nodes) and two more windows.
func bigTree() {
 graph = [0: Array(10..<30), 500: [501], 600: [601]]
 roles = [0: "AXWindow", 500: "AXWindow", 600: "AXWindow", 501: "AXButton", 601: "AXButton"]
 names = [501: "Other A", 601: "Other B"]; unreadable = []
 for group in 10..<30 {
  let kids = Array((group * 1000)..<(group * 1000 + 150))
  graph[group] = kids
  for kid in kids { roles[kid] = "AXButton"; names[kid] = "b\(kid)" }
 }
 frontRoots = [0]
}
bigTree()
out["big_unstopped"] = brief(observation([0, 500, 600], true))
var stops: [[String: Any]] = []
// A stop after every 10th node read, through the first pass and the resume.
for n in stride(from: 1, through: 2501, by: 10) {
 stopAfterReads = n
 var row = brief(observation([0, 500, 600], true)); row["stop_at"] = n
 stops.append(row)
}
out["stops"] = stops
// The ordinary walk never asks.
stopAfterReads = 5
out["big_plain_with_stop"] = brief(observation([0, 500, 600], false))
stopAfterReads = nil
out["big_plain"] = brief(observation([0, 500, 600], false))
// A fresh observation after a stopped one starts over and can be whole.
tabStrip(150); frontRoots = [0]
stopAfterReads = 40
out["tabs150_stopped"] = brief(observation([0], true))
stopAfterReads = nil
out["tabs150_resumed"] = brief(observation([0], true))
// A stop that comes only once every node was read: still not whole.
stopAfterReads = 155
out["tabs150_stop_last"] = brief(observation([0], true))
stopAfterReads = nil
// AXMain before the walks, the web area's AXURL during them, then AXMain
// again while marking the front window.
stopAfterAttrReads = 3
out["tabs150_stop_after_walks"] = brief(observation([0], true))
stopAfterAttrReads = nil
// An unlatched stop handed to the walk directly: it still stops reading.
tabStrip(150); stopAfterReads = 77
out["raw_walk_stop"] = single(true, rawStop: true)
stopAfterReads = nil
print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
