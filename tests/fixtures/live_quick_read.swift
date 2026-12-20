// Synthetic tree for the shared walk, observe's window loop and its custom
// select block, sliced from helper/HaejoHelper.swift by
// tests/test_live_quick_read.py. Elements are integers; nothing here touches
// accessibility, the screen or another app.
import Foundation
typealias AXUIElement = Int
typealias pid_t = Int32
let kAXRoleAttribute = "AXRole", kAXWindowRole = "AXWindow", kAXEnabledAttribute = "AXEnabled"
let kAXSelectedAttribute = "AXSelected", kAXChildrenAttribute = "AXChildren"
let maxTreeNodes = 2500, maxChildrenPerNode = 60
let interactableRoles: Set<String> = ["AXWindow", "AXButton", "AXRadioButton", "AXPopUpButton"]

var graph: [Int: [Int]] = [:]
var roles: [Int: String] = [:]
var names: [Int: String] = [:]
var frontRoots: Set<Int> = []
var packetReads: [Int] = []
var omissions: [[String: Int]] = []
// One AXUIElementCopyActionNames round trip per call that gets past the
// readSecondaryActions guard, as in the real secondaryActionsOf.
var actionReads: [Int] = []
var selectCalls = 0

struct ObservationNodeSnapshot {
 let node: Int
 init?(_ node: Int) { packetReads.append(node); self.node = node }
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
func str(_ el: Int, _ key: String) -> String? { key == "AXRole" ? roles[el] ?? "AXGroup" : nil }
func attr(_ el: Int, _ key: String) -> Any? { key == "AXMain" ? frontRoots.contains(el) : nil }
func label(_ el: Int, quoteValues: Bool) -> String { "" }
var readSecondaryActions = true
func secondaryActionsOf(_ el: Int) -> [String] {
 guard readSecondaryActions else { return [] }
 actionReads.append(el)
 return ["AXRadioButton", "AXPopUpButton"].contains(roles[el] ?? "") ? ["AXShowMenu"] : []
}
func windowControlElement(_ node: Int, _ key: String) -> Int? { nil }
enum ObservationOmission { case node(Int, depth: Int); case children(parent: Int, start: Int, count: Int, firstSkipped: Int, depth: Int) }
var observationOmission: ((ObservationOmission) -> Void)? = nil
var walkSeen: Set<Int>? = nil
func documentURLSyntaxPath(_ value: String) -> String? { nil }
func quotedLabelValue(_ value: String) -> String? { nil }
func observationStrictReadFailed(_ snapshot: ObservationNodeSnapshot?) -> Bool { snapshot == nil }
func liveReadStopped() -> Bool { false }
func customSelects(_ p: pid_t, _ elements: [Int], obsID: String, candidates: [Int]? = nil) -> [String: Any] {
 selectCalls += 1
 var out: [String: Any] = [:]
 for i in candidates ?? [] { out[String(i)] = ["state": "closed", "options": []] }
 return out
}
func milliseconds(since start: UInt64) -> Int { 0 }

//__WALK__

func record(_ omission: ObservationOmission) {
 switch omission {
 case .node(let node, let depth): omissions.append(["node": node, "depth": depth])
 case .children(let parent, let start, let count, let first, let depth):
  omissions.append(["parent": parent, "start": start, "count": count, "first": first, "depth": depth])
 }
}

/// observe's window loop and its custom select block, as one observation.
func observation(_ windows: [Int], _ strictTraversal: Bool) -> [String: Any] {
 let reveal: [String]? = nil
 packetReads = []; omissions = []; actionReads = []; selectCalls = 0
//__LOOP__
 observationOmission = nil
 let p: pid_t = 1
 let obsID = "s-fixture"
 var reply: [String: Any] = [:]
//__SELECTS__
 return ["lines": lines, "elements": elements, "visited": visited, "truncated": truncated,
         "packet_reads": packetReads, "action_reads": actionReads, "omissions": omissions,
         "metric_action_reads": metrics.secondaryActionReads, "select_calls": selectCalls,
         "has_custom_selects": reply["custom_selects"] != nil,
         "custom_selects": reply["custom_selects"] ?? NSNull()]
}

func page(tabs: Int, popups: Int = 0) {
 // window 0 > tab group 2 > tabs; window 0 > web area 3 > buttons and popups
 let tabIDs = Array(100..<(100 + tabs))
 let pageIDs = Array(5000..<(5000 + 20 + popups))
 graph = [0: [2, 3], 2: tabIDs, 3: pageIDs]
 roles = [0: "AXWindow", 2: "AXTabGroup", 3: "AXWebArea"]
 names = [:]
 for (i, tab) in tabIDs.enumerated() { roles[tab] = "AXRadioButton"; names[tab] = "Tab \(i)" }
 for (i, el) in pageIDs.enumerated() {
  roles[el] = i < 20 ? "AXButton" : "AXPopUpButton"; names[el] = i < 20 ? "Field \(i)" : "Choice \(i)"
 }
 // Two tabs past the ordinary cap with one title: the ambiguity stays visible.
 if tabs > 80 { names[170] = "Docs"; names[175] = "Docs" }
 frontRoots = [0]
}

var out: [String: Any] = [:]
for tabs in [12, 90, 160] {
 page(tabs: tabs, popups: 3)
 out["tabs\(tabs)_strict"] = observation([0], true)
 out["tabs\(tabs)_plain"] = observation([0], false)
}
// Two windows, the second not in front: the ordinary hint rule still applies.
page(tabs: 30, popups: 1)
graph[900] = [901]; roles[900] = "AXWindow"; roles[901] = "AXButton"; names[901] = "Back window"
out["windows_strict"] = observation([0, 900], true)
out["windows_plain"] = observation([0, 900], false)
print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
