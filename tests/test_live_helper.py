"""Haejo Live v1, helper side: rules checked without a screen.

A small Swift program compiles helper/LiveDirective.swift with synthetic
element facts and mocked AX calls (no AX tree, no app, no input) and prints
what each rule decided. The helper's own wiring is checked structurally and
by type-checking the whole helper from build.sh's source list. Nothing here
launches the helper, signs anything or reads another app.
"""
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper'
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'
EPOCH = '0123456789abcdef0123456789abcdef'
EPOCH2 = 'fedcba9876543210fedcba9876543210'


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


def sdk_args():
    return ['-sdk', SDK] if Path(SDK).exists() else []


HARNESS = r'''
import Foundation
import CoreGraphics
import ApplicationServices

var out: [String: Any] = [:]

// ---------------------------------------------------------------- wire values
out["epoch"] = ["0123456789abcdef0123456789abcdef", "0123456789ABCDEF0123456789abcdef",
                "0123456789abcdef0123456789abcde", "0123456789abcdef0123456789abcdeg"].map { HaejoLive.epoch($0) != nil }
out["epoch_nonstring"] = HaejoLive.epoch(NSNumber(value: 1)) != nil
out["binding"] = [String(repeating: "a", count: 64), String(repeating: "A", count: 64), String(repeating: "a", count: 63)]
    .map { HaejoLive.binding($0) != nil }
let digitCases: [Any] = ["1", "999999999999", "0", "007", "1234567890123", "12a", " 1", "\u{FF11}", "-1", "1.5", "", NSNumber(value: 5), "\u{0661}"]
out["digits"] = digitCases.map { HaejoLive.positiveDigits($0) ?? "-" }
out["whole"] = [NSNumber(value: 3), NSNumber(value: true), NSNumber(value: 1.5), "3" as NSString].map { (HaejoLive.wholeNumber($0) ?? -1) as Int }
out["amount_label"] = ["금액", "결제 금액", "Amount", "AMOUNT due", "Total", ""].map(HaejoLive.isAmountLabel)
// Parity vectors shared with Python's amount-label rule (NFC, not NFKC):
// decomposed Hangul is the same label; fullwidth Latin, a spaced "금 액" and
// another script's word are not.
let decomposed = "식비 금액".decomposedStringWithCanonicalMapping
out["amount_label_parity"] = [
    decomposed.unicodeScalars.count != "식비 금액".unicodeScalars.count,
    HaejoLive.isAmountLabel(decomposed), HaejoLive.stableLabel(decomposed),
    HaejoLive.isAmountLabel("\u{FF21}\u{FF2D}\u{FF2F}\u{FF35}\u{FF2E}\u{FF34}"),
    HaejoLive.isAmountLabel("\u{FF41}\u{FF4D}\u{FF4F}\u{FF55}\u{FF4E}\u{FF54}"),
    HaejoLive.isAmountLabel("금 액"), HaejoLive.isAmountLabel("식비 금 액"), HaejoLive.isAmountLabel("金額"),
]
out["submit_label"] = ["제출", "Submit", "submit", " Submit ", "Send", "제출하기"].map(HaejoLive.isSubmitLabel)
out["fixture"] = ["haejo-live-abc1-amount", "haejo-live-abc1-submit", "haejo-live-ABC-amount", "haejo-live--amount",
                  "haejo-live-" + String(repeating: "a", count: 33) + "-submit", "x-haejo-live-a-amount", "haejo-live-a-b-amount"]
    .map { HaejoLive.fixture($0).map { $0.key + ":" + $0.part.rawValue } ?? "-" }
out["display"] = HaejoLive.display("a\nb\u{7}c\u{202E}" + String(repeating: "x", count: 200), limit: 10)
out["fixture_page"] = [
    "http://127.0.0.1:8765/expense", "http://127.0.0.1:65535/expense", "http://127.0.0.1:1024/expense",
    "http://127.0.0.1:80/expense", "http://127.0.0.1:65536/expense", "http://127.0.0.1:08765/expense",
    "http://127.0.0.1/expense", "http://127.0.0.1:/expense", "https://127.0.0.1:8765/expense",
    "HTTP://127.0.0.1:8765/expense", "http://localhost:8765/expense", "http://127.0.0.2:8765/expense",
    "http://127.0.0.1:8765/expense/", "http://127.0.0.1:8765/expense?x=1", "http://127.0.0.1:8765/expense#a",
    "http://user@127.0.0.1:8765/expense", "http://127.0.0.1:8765/other/expense", "http://127.0.0.1:8765@evil.example/expense",
    "http://127.0.0.1:8765/Expense", "http://127.0.0.1:８７６５/expense", "http://127.0.0.1:8765/expense ",
    "data:text/html,http://127.0.0.1:8765/expense", "http://[::1]:8765/expense", "",
].map(HaejoLive.fixturePage)
out["bound_page"] = ["https://example.com/pay", "file:///tmp/a.html", "http://u:p@example.com/", "javascript:alert(1)",
                     "about:blank", "https://example.com/a b", "", "https://example.com/\u{202E}"].map { HaejoLive.boundPage($0) != nil }
out["stable_label"] = ["금액", "Amount", "  ", "12000", "금액\u{202E}", "a\nb", String(repeating: "a", count: 121), "\u{E000}금액"]
    .map(HaejoLive.stableLabel)
out["stable_identifier"] = ["amount", "expense-amount", "haejo-live-0123456789abcdef0123456789abcdef-amount", "_NS:8", ":r1:",
                            "ember12345", "field-a3f9c2d1e5", "12345", "amount.total_v2", "a b", "금액", "", "1amount"]
    .map(HaejoLive.stableIdentifier)
out["valid_frame"] = [CGRect(x: 0, y: 0, width: 10, height: 10), CGRect(x: CGFloat.nan, y: 0, width: 1, height: 1),
                      CGRect(x: 0, y: 0, width: CGFloat.infinity, height: 1), CGRect(x: 2e6, y: 0, width: 1, height: 1),
                      CGRect(x: 0, y: 0, width: -5, height: 1)].map(HaejoLive.validFrame)
out["wire_rect"] = [CGRect(x: 10.4, y: -20.6, width: 3.5, height: 4), CGRect(x: 0, y: 0, width: 0.3, height: 10),
                    CGRect(x: 0, y: 0, width: 100_000, height: 1), CGRect(x: 0, y: 0, width: 100_001, height: 1),
                    CGRect(x: -1_000_000, y: 1_000_000, width: 1, height: 1), CGRect(x: 1_000_000.6, y: 0, width: 1, height: 1),
                    CGRect(x: CGFloat.nan, y: 0, width: 1, height: 1)].map { HaejoLive.wireRect($0) ?? [] }
out["static_code"] = ["live_scope_changed", "a", String(repeating: "a", count: 64), String(repeating: "a", count: 65),
                      "Live_scope", "live-scope", "1live", "", "live scope", "live_\u{e9}"].map { HaejoLive.staticCode($0) != nil }
let heavy = String(repeating: "e\u{301}\u{302}\u{303}\u{304}\u{305}", count: 120)
out["display_bytes"] = [HaejoLive.display(heavy, limit: 120).utf8.count, HaejoLive.display(String(repeating: "가", count: 300), limit: 120).utf8.count]
out["heavy_label_stable"] = HaejoLive.stableLabel(heavy)
out["rect_safe"] = [HaejoLive.rect(CGRect(x: CGFloat.nan, y: 0, width: 1, height: 1)),
                    HaejoLive.rect(CGRect(x: 1e300, y: 0, width: 1, height: 1)), HaejoLive.rect(nil),
                    HaejoLive.rect(CGRect(x: 10.4, y: -20.6, width: 3.5, height: 4))]

// ---------------------------------------------------------------- admission
func admitted(_ c: HaejoLiveConnection, _ m: [String: Any]) -> [String: Any] {
    var msg = m
    let a = c.admit(&msg)
    var r: [String: Any] = ["keys": msg.keys.sorted()]
    switch a {
    case .ordinary: r["result"] = "ordinary"
    case .refused(let code): r["result"] = "refused:" + code
    case .live(let req):
        r["result"] = "live"
        r["epoch"] = req.epoch; r["pid"] = Int(req.pid); r["binding"] = req.binding ?? ""
        if let action = req.action { r["action"] = "\(action)" }
    }
    r["invalidated"] = c.invalidated
    r["act_used"] = c.actUsed
    r["epoch_now"] = c.currentEpoch ?? ""
    return r
}
let E = "0123456789abcdef0123456789abcdef"
let E2 = "fedcba9876543210fedcba9876543210"
let B = String(repeating: "b", count: 64)
func obs(_ e: String = E, pid: Any = 42, window: Any = 7, extra: [String: Any] = [:]) -> [String: Any] {
    var m: [String: Any] = ["type": "observe", "target": "com.apple.Safari", "window_scope_id": window,
                            "require_window": true, "live_epoch": e, "live_pid": pid, "task_id": "t"]
    m.merge(extra) { _, n in n }; return m
}
func act(_ action: [String: Any], e: String = E, binding: Any? = B, extra: [String: Any] = [:]) -> [String: Any] {
    var m: [String: Any] = ["type": "act", "target": "com.apple.Safari", "window_scope_id": 7, "obs_id": "s1",
                            "action": action, "live_epoch": e, "live_pid": 42]
    if let binding { m["live_binding"] = binding }
    m.merge(extra) { _, n in n }; return m
}
final class Clock { var now = 100.0 }
var adm: [String: Any] = [:]
do {
    let reg = HaejoLiveEpochs()
    let c = HaejoLiveConnection(epochs: reg)
    adm["ping_unbound"] = admitted(c, ["type": "ping"])
    adm["bind"] = admitted(c, obs())
    adm["ping_bound"] = admitted(c, ["type": "ping"])
    adm["observe_again"] = admitted(c, obs())
    adm["task_release_bound"] = admitted(c, ["type": "task_release", "task_id": "t"])
    adm["release_bound"] = admitted(c, ["type": "release_targets"])
    adm["observe_after_release"] = admitted(c, obs())
    adm["downgrade"] = admitted(c, ["type": "observe", "target": "com.apple.Safari", "window_scope_id": 7])
    adm["after_invalid"] = admitted(c, ["type": "ping"])
    let reuse = HaejoLiveConnection(epochs: reg)
    adm["reused_epoch"] = admitted(reuse, obs())
    let stale = HaejoLiveConnection(epochs: reg)
    adm["stale_bind"] = admitted(stale, obs(E2))
    adm["stale_epoch"] = admitted(stale, obs(E))
    let fresh = { () -> HaejoLiveConnection in let x = HaejoLiveConnection(epochs: HaejoLiveEpochs()); _ = { var m = obs(); _ = x.admit(&m) }(); return x }
    adm["act_set"] = admitted(fresh(), act(["name": "set_value", "element_index": 3, "value": "12000"]))
    adm["act_click"] = admitted(fresh(), act(["name": "click", "element_index": 4], extra: ["click_deadline_uptime": 100.0]))
    let twice = fresh()
    _ = admitted(twice, act(["name": "click", "element_index": 4]))
    adm["act_second"] = admitted(twice, act(["name": "click", "element_index": 4]))
    // The one act stays spent across a release and a fresh observation.
    let spent = fresh()
    _ = admitted(spent, act(["name": "set_value", "element_index": 3, "value": "5"]))
    adm["spent_release"] = admitted(spent, ["type": "release_targets"])
    adm["spent_observe"] = admitted(spent, obs())
    adm["spent_act"] = admitted(spent, act(["name": "click", "element_index": 4]))
    adm["act_no_binding"] = admitted(fresh(), act(["name": "click", "element_index": 4], binding: nil))
    adm["act_bad_binding"] = admitted(fresh(), act(["name": "click", "element_index": 4], binding: "B" + String(repeating: "b", count: 63)))
    adm["act_leading_zero"] = admitted(fresh(), act(["name": "set_value", "element_index": 3, "value": "0012"]))
    adm["act_text"] = admitted(fresh(), act(["name": "set_value", "element_index": 3, "value": "12 apples"]))
    adm["act_type_text"] = admitted(fresh(), act(["name": "type_text", "element_index": 3, "text": "1"]))
    adm["act_key"] = admitted(fresh(), act(["name": "press_key", "element_index": 3, "key": "Return"]))
    adm["act_point"] = admitted(fresh(), act(["name": "click", "element_index": 3, "point": ["x": 1, "y": 1]]))
    adm["act_click_point"] = admitted(fresh(), act(["name": "click_point", "element_index": 3, "point": ["x": 1, "y": 1]]))
    adm["act_paste"] = admitted(fresh(), act(["name": "set_value", "element_index": 3, "value": "5", "input_method": "paste"]))
    adm["act_route"] = admitted(fresh(), act(["name": "click", "element_index": 3, "route": "pointer"]))
    adm["act_bool_index"] = admitted(fresh(), act(["name": "click", "element_index": true]))
    adm["act_submit_authorized"] = admitted(fresh(), act(["name": "click", "element_index": 3], extra: ["submit_authorized": true]))
    adm["act_coordinate"] = admitted(fresh(), act(["name": "click", "element_index": 3], extra: ["coordinate_authorized": true]))
    adm["act_window_input"] = admitted(fresh(), act(["name": "click", "element_index": 3], extra: ["window_input_authorized": true]))
    adm["act_sensitive"] = admitted(fresh(), act(["name": "set_value", "element_index": 3, "value": "5"], extra: ["sensitive_input_authorized": true]))
    adm["act_set_deadline"] = admitted(fresh(), act(["name": "set_value", "element_index": 3, "value": "5"], extra: ["click_deadline_uptime": 1.0]))
    adm["act_stale_epoch"] = admitted(fresh(), act(["name": "click", "element_index": 3], e: E2))
    adm["act_other_pid"] = admitted(fresh(), act(["name": "click", "element_index": 3], extra: ["live_pid": 43]))
    adm["act_other_target"] = admitted(fresh(), act(["name": "click", "element_index": 3], extra: ["target": "com.google.Chrome"]))
    adm["act_other_window"] = admitted(fresh(), act(["name": "click", "element_index": 3], extra: ["window_scope_id": 8]))
    adm["observe_other_window"] = admitted(fresh(), obs(window: 8))
    adm["act_before_observe"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), act(["name": "click", "element_index": 3]))
    adm["observe_with_binding"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(extra: ["live_binding": B]))
    adm["no_scope"] = { var m = obs(); m.removeValue(forKey: "window_scope_id"); return admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), m) }()
    adm["bool_scope"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(window: true))
    adm["fraction_scope"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(window: 7.5))
    adm["no_pid"] = { var m = obs(); m.removeValue(forKey: "live_pid"); return admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), m) }()
    adm["bool_pid"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(pid: true))
    adm["zero_pid"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(pid: 0))
    adm["stray_field"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(extra: ["live": ["x": 1]]))
    adm["reveal"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(extra: ["reveal": ["a"]]))
    adm["continuation"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), obs(extra: ["continuation": "c"]))
    adm["capture"] = admitted(HaejoLiveConnection(epochs: HaejoLiveEpochs()), ["type": "capture", "target": "x", "live_epoch": E, "live_pid": 42])
    let mixed = HaejoLiveConnection(epochs: HaejoLiveEpochs())
    adm["mixed_first"] = admitted(mixed, ["type": "observe", "target": "com.apple.Safari"])
    adm["mixed_then_live"] = admitted(mixed, obs())
    let ordinary = HaejoLiveConnection(epochs: HaejoLiveEpochs())
    var plain: [String: Any] = ["type": "act", "target": "x", "obs_id": "s", "action": ["name": "type_text", "element_index": 1, "text": "hi"], "submit_authorized": true]
    let before = plain.keys.sorted()
    let a = ordinary.admit(&plain)
    adm["ordinary_untouched"] = a == .ordinary && plain.keys.sorted() == before
    // Expiry: the directive's connection serves live requests for a bounded time.
    let clock = Clock()
    let timed = HaejoLiveConnection(epochs: HaejoLiveEpochs(), clock: { clock.now }, lifetime: 90)
    _ = admitted(timed, obs())
    clock.now += 89
    adm["before_expiry"] = admitted(timed, obs())
    clock.now += 1
    adm["at_expiry_epoch"] = timed.currentEpoch ?? "nil"
    adm["at_expiry"] = admitted(timed, act(["name": "click", "element_index": 3]))
    let nanClock = HaejoLiveConnection(epochs: HaejoLiveEpochs(), clock: { Double.nan }, lifetime: 90)
    _ = admitted(nanClock, obs())
    adm["nan_clock_expired"] = nanClock.expired
    // The process instance is pinned by the first live observation.
    let pinned = fresh()
    adm["pin"] = [pinned.pin(start: 10.5), pinned.pin(start: 10.5), pinned.pin(start: 11)]
    adm["pin_unbound"] = HaejoLiveConnection(epochs: HaejoLiveEpochs()).pin(start: 1)
}
out["admission"] = adm

// ---------------------------------------------------------------- snapshot
let PAGE = "http://127.0.0.1:8765/expense"
let window = CGRect(x: 100, y: 100, width: 800, height: 600)
let scope = HaejoLiveScope(bundle: "com.apple.Safari", pid: 42, start: 1234.5, windowID: 7, windowFrame: window,
                           frontPID: 42, onScreen: true, windowFront: true)
func web(_ f: inout HaejoLiveFacts, page: String? = PAGE, area: Int = 99, top: Bool = true) {
    f.web = true; f.webTopLevel = top; f.webArea = area; f.page = page
}
func field(_ id: String, label: String = "금액", value: String? = "", enabled: Bool = true, settable: Bool = true,
           subrole: String = "", frame: CGRect? = CGRect(x: 200, y: 200, width: 120, height: 24), onPage: Bool = true) -> HaejoLiveFacts {
    var f = HaejoLiveFacts(); f.role = "AXTextField"; f.subrole = subrole; f.description = label; f.identifier = id
    f.frame = frame; f.enabled = enabled; f.valueSettable = settable; f.value = value
    if onPage { web(&f) }
    return f
}
func button(_ id: String, title: String = "제출", enabled: Bool = true, pressable: Bool = true, onPage: Bool = true) -> HaejoLiveFacts {
    var f = HaejoLiveFacts(); f.role = "AXButton"; f.title = title; f.identifier = id
    f.frame = CGRect(x: 200, y: 260, width: 80, height: 24); f.enabled = enabled; f.pressable = pressable
    if onPage { web(&f) }
    return f
}
func snap(_ elements: [HaejoLiveFacts], complete: Bool = true, epoch: String = E, scope s: HaejoLiveScope = scope) -> HaejoLiveSnapshot {
    HaejoLiveSnapshotBuilder.build(epoch: epoch, obsID: "s1", scope: s,
        elements: elements.enumerated().map { (index: $0.offset, facts: $0.element) }, complete: complete)
}
func kinds(_ s: HaejoLiveSnapshot) -> [String] {
    s.items.map { "\($0.index):\($0.kind?.rawValue ?? "-"):\($0.binding.isEmpty ? "" : "B"):\($0.value)" }
}
func pair(_ amount: HaejoLiveFacts, _ submit: HaejoLiveFacts, scope s: HaejoLiveScope = scope) -> [String] {
    kinds(snap([amount, submit], scope: s))
}
let A = field("haejo-live-k1-amount", value: "5000")
let S = button("haejo-live-k1-submit")
var sn: [String: Any] = [:]
var group = HaejoLiveFacts(); group.role = "AXGroup"; group.description = "그룹"; group.frame = CGRect(x: 110, y: 110, width: 10, height: 10)
var unnamed = HaejoLiveFacts(); unnamed.role = "AXButton"; unnamed.frame = CGRect(x: 110, y: 110, width: 10, height: 10)
var outside = button("out", title: "Elsewhere"); outside.frame = CGRect(x: 5000, y: 5000, width: 10, height: 10)
let base: [HaejoLiveFacts] = [
    group,                                                    // 0 not an item
    A,                                                        // 1 amount
    S,                                                        // 2 submit
    field("pw", label: "Amount PIN", value: "1234", subrole: "AXSecureTextField"), // 3 secure: excluded
    field("name", label: "이름", value: "123"),                // 4 item, not eligible, value hidden
    field("dup", label: "Amount"), field("dup", label: "Amount"), // 5,6 duplicate ids
    field("off", label: "금액", enabled: false),               // 7 disabled
    field("ro", label: "금액", settable: false),               // 8 not settable
    field("words", label: "금액", value: "1,000"),             // 9 non-numeric value
    button("haejo-live-k2-submit"),                           // 10 no paired amount
    button("haejo-live-k1x-submit", title: "Send"),           // 11 wrong label
    unnamed,                                                  // 12 unnamed: not an item
    outside,                                                  // 13 outside window
    field("", label: "금액"),                                  // 14 no identifier
    field("_NS:8", label: "금액"),                              // 15 generated identifier
    field("field-a3f9c2d1e5", label: "Amount"),               // 16 generated identifier
    field("paused", label: "금액", enabled: false),            // 17 disabled candidate (unstable labels: below)
    field("fullwidth", label: "금액", value: "\u{FF11}\u{FF12}"), // 18 non-ASCII digits
]
let s1 = snap(base)
sn["kinds"] = kinds(s1)
sn["complete"] = s1.complete
let wire = s1.wire!
sn["wire_keys"] = wire.keys.sorted()
sn["item_keys"] = ((wire["items"] as! [[String: Any]]).first ?? [:]).keys.sorted()
sn["wire_window"] = [wire["window_frame"] as! [Int], [wire["pid"] as! Int, wire["window_id"] as! Int]]
sn["wire_json"] = String(data: try! JSONSerialization.data(withJSONObject: wire, options: [.sortedKeys]), encoding: .utf8)!
let again = snap(base)
sn["same_ui_same_binding"] = again.items.map(\.binding) == s1.items.map(\.binding)
let otherEpoch = snap(base, epoch: E2)
sn["epoch_changes_binding"] = otherEpoch.item(1)!.binding != s1.item(1)!.binding && otherEpoch.item(2)!.binding != s1.item(2)!.binding
var changed = base; changed[1] = field("haejo-live-k1-amount", value: "5001")
let s2 = snap(changed)
sn["value_changes_amount_and_submit"] = s2.item(1)!.binding != s1.item(1)!.binding && s2.item(2)!.binding != s1.item(2)!.binding
var moved = base; moved[2].frame = CGRect(x: 201, y: 260, width: 80, height: 24)
sn["frame_changes_submit"] = snap(moved).item(2)!.binding != s1.item(2)!.binding && snap(moved).item(1)!.binding == s1.item(1)!.binding
var relabeled = base; relabeled[1].description = "Amount (USD)"
sn["label_changes_binding"] = snap(relabeled).item(1)!.binding != s1.item(1)!.binding
var otherStart = scope; otherStart.start = 1234.75
sn["process_start_changes_binding"] = snap(base, scope: otherStart).item(1)!.binding != s1.item(1)!.binding
var otherPage = base; otherPage[1].page = "http://127.0.0.1:8766/expense"
sn["page_changes_amount_binding"] = snap(otherPage).item(1)!.binding != s1.item(1)!.binding
var reloaded = base; reloaded[1].webArea = 100; reloaded[2].webArea = 100
sn["web_area_changes_binding"] = snap(reloaded).item(1)!.binding != s1.item(1)!.binding && snap(reloaded).item(2)!.binding != s1.item(2)!.binding
var emptied = base; emptied[1] = field("haejo-live-k1-amount", value: "")
sn["empty_amount_no_submit"] = kinds(snap(emptied)).filter { $0.hasPrefix("1:") || $0.hasPrefix("2:") }
// Where a submit may be bound: Safari in front, on screen, one top-level fixture page.
func withScope(_ change: (inout HaejoLiveScope) -> Void) -> HaejoLiveScope { var s = scope; change(&s); return s }
var cases: [String: [String]] = [:]
cases["ok"] = pair(A, S)
cases["chrome"] = pair(A, S, scope: withScope { $0.bundle = "com.google.Chrome" })
cases["background"] = pair(A, S, scope: withScope { $0.frontPID = 77 })
cases["no_front"] = pair(A, S, scope: withScope { $0.frontPID = 0 })
cases["off_screen"] = pair(A, S, scope: withScope { $0.onScreen = false })
cases["window_behind"] = pair(A, S, scope: withScope { $0.windowFront = false })
do {
    var a = A, s = S; a.ancestryUnknown = true; s.ancestryUnknown = true; cases["ancestry_unknown"] = pair(a, s)
    cases["ancestry_unknown_snapshot"] = [snap([a, s]).complete ? "complete" : "partial"]
}
for (name, page) in [("query", PAGE + "?a=1"), ("fragment", PAGE + "#x"), ("https", "https://127.0.0.1:8765/expense"),
                     ("localhost", "http://localhost:8765/expense"), ("port", "http://127.0.0.1:80/expense"),
                     ("userinfo", "http://u@127.0.0.1:8765/expense"), ("external", "https://example.com/expense")] {
    var a = A, s = S; a.page = page; s.page = page
    cases["page_" + name] = pair(a, s)
}
do { var s = S; s.page = "http://127.0.0.1:8766/expense"; cases["pages_differ"] = pair(A, s) }
do { var s = S; s.webArea = 5; cases["areas_differ"] = pair(A, s) }
do { var a = A, s = S; a.webTopLevel = false; s.webTopLevel = false; cases["iframe"] = pair(a, s) }
do { var s = S; s.webTopLevel = false; cases["button_iframe"] = pair(A, s) }
do { var a = A; a.page = nil; cases["amount_no_page"] = pair(a, S) }
do { cases["native"] = pair(field("haejo-live-k1-amount", value: "5000", onPage: false), button("haejo-live-k1-submit", onPage: false)) }
do { cases["native_other_app"] = pair(field("haejo-live-k1-amount", value: "5000", onPage: false), button("haejo-live-k1-submit", onPage: false),
                                     scope: withScope { $0.bundle = "com.example.expense" }) }
do { var a = A; a.web = false; cases["native_claims_page"] = pair(a, S) }
sn["submit_cases"] = cases
let partial = snap(base, complete: false)
sn["incomplete"] = [partial.complete ? "complete" : "partial"] + kinds(partial).filter { $0.contains(":B:") || $0.contains("amount") || $0.contains("submit") }
var many = base
for i in 0..<210 { many.append(button("b\(i)", title: "B\(i)")) }
let big = snap(many)
sn["oversize"] = [big.complete ? "complete" : "partial", String(big.items.count), String(big.items.filter { !$0.binding.isEmpty }.count)]
var crowd = [A, S]
for i in 0..<16 { crowd.append(field("extra\(["a","b","c","d","e","f","g","h","i","j","k","l","m","n","o","p"][i])", label: "금액")) }
sn["too_many_candidates"] = snap(crowd).complete
var nanFrame = base; nanFrame[17] = field("nanframe", label: "금액", frame: nil)
sn["candidate_without_frame"] = snap(nanFrame).complete
var unknownPath = base; unknownPath[17].ancestryUnknown = true
sn["candidate_unknown_ancestry"] = snap(unknownPath).complete
var unknownOther = base; unknownOther[0].ancestryUnknown = true
sn["non_candidate_unknown_ancestry"] = snap(unknownOther).complete
var badWindow = scope; badWindow.windowFrame = CGRect(x: CGFloat.nan, y: 0, width: 800, height: 600)
let bw = snap(base, scope: badWindow)
sn["bad_window"] = [bw.complete ? "complete" : "partial", bw.wire == nil ? "no_wire" : "wire"]
let bwReply = bw.reply(target: "com.apple.Safari")
sn["bad_window_reply"] = [bwReply["type"] as! String, bwReply["error"] as! String, bwReply["effect"] as! String]
var hugeWindow = scope; hugeWindow.windowFrame = CGRect(x: 0, y: 0, width: 100_001, height: 600)
sn["huge_window"] = [snap(base, scope: hugeWindow).complete ? "complete" : "partial", snap(base, scope: hugeWindow).wire == nil ? "no_wire" : "wire"]
let okReply = s1.reply(target: "com.apple.Safari")
sn["reply_keys"] = okReply.keys.sorted()
sn["reply_obs"] = [okReply["type"] as! String, okReply["obs_id"] as! String, okReply["target"] as! String]
// What a snapshot over `elements` shows: every row keeps its observation
// index and the very element read there (nothing renumbered), and which shown
// rows a spoken name could confuse with the element at `probe`.
func excerpt(_ s: HaejoLiveSnapshot, _ elements: [HaejoLiveFacts], probe: Int) -> [String: Any] {
    let key = HaejoLiveSnapshotBuilder.nameKey(HaejoLiveSnapshotBuilder.wireLabel(elements[probe]))
    let wire = s.wire.map { String(data: try! JSONSerialization.data(withJSONObject: $0, options: [.sortedKeys]), encoding: .utf8)! }
    return ["complete": s.complete, "bound": s.items.filter { !$0.binding.isEmpty }.count,
            "kinds": s.items.filter { $0.kind != nil }.count, "indices": s.items.map(\.index),
            "keep_index": s.items.allSatisfy { (0..<elements.count).contains($0.index) && $0.facts == elements[$0.index] },
            "lookalikes": s.items.filter { $0.index != probe && HaejoLiveSnapshotBuilder.nameKey(
                HaejoLiveSnapshotBuilder.wireLabel($0.facts)) == key }.map(\.index),
            "wire_json": wire ?? ""]
}
// An amount (or fixture submit) not wholly inside the window would silently
// drop out of the rows: the snapshot is partial and binds nothing. Unrelated
// named items stay listed for locate-only use, under their own indices. One
// that is not visible (outside the window, partly or wholly, without a usable
// frame, or thinner than the overlay draws) is not shown, nor is any visible
// look-alike of its name, which a spoken name would otherwise find instead.
var offscreen: [String: [String: Any]] = [:]
let hiddenFrames: [(String, CGRect?, Bool)] = [
    ("partly_outside", CGRect(x: 880, y: 200, width: 120, height: 24), true),
    ("wholly_outside", CGRect(x: 5000, y: 5000, width: 120, height: 24), true),
    ("disabled_outside", CGRect(x: 5000, y: 5000, width: 120, height: 24), false),
    ("zero_size", CGRect(x: 200, y: 200, width: 0.3, height: 24), true),
    ("no_frame", nil, true),
    ("above", CGRect(x: 200, y: 50, width: 120, height: 24), true),
    ("thin_inside", CGRect(x: 200, y: 200, width: 3, height: 24), true),
    ("thin_disabled_inside", CGRect(x: 200, y: 200, width: 3, height: 24), false)]
for (name, frame, enabled) in hiddenFrames {
    var elements = base; elements.append(field("hidden-amount", label: "금액", enabled: enabled, frame: frame))
    offscreen[name] = excerpt(snap(elements), elements, probe: elements.count - 1)
}
let hiddenSubmits: [(String, CGRect?)] = [("submit_outside", CGRect(x: 5000, y: 5000, width: 80, height: 24)),
                                          ("submit_partly_outside", CGRect(x: 860, y: 300, width: 80, height: 24)),
                                          ("submit_no_frame", nil),
                                          ("submit_thin_inside", CGRect(x: 200, y: 300, width: 80, height: 3))]
for (name, frame) in hiddenSubmits {
    var elements = base; var hidden = button("haejo-live-k9-submit"); hidden.frame = frame
    elements.append(hidden)
    offscreen[name] = excerpt(snap(elements), elements, probe: elements.count - 1)
}
do {
    var elements = base; var inside = field("visible-amount", label: "금액"); inside.frame = CGRect(x: 100, y: 100, width: 800, height: 600)
    elements.append(inside)
    offscreen["edge_inside"] = excerpt(snap(elements), elements, probe: elements.count - 1)
}
sn["offscreen_candidates"] = offscreen
// Deliberately unstable labels at index 17 of the same snapshot shape, apart
// from the ordinary baseline: a bidi control the wire replaces, and a label
// the wire cuts short of naming an amount.
var unstable: [String: [String: Any]] = [:]
do {
    var elements = base; elements[17] = field("bidi", label: "금액\u{202E}")
    unstable["bidi"] = excerpt(snap(elements), elements, probe: 17)
    unstable["bidi"]!["kind_rows"] = kinds(snap(elements))
    unstable["bidi"]!["candidate"] = elements[17].candidate
}
do {
    var elements = base; elements[17] = field("cut", label: String(repeating: "가", count: 119) + "금액")
    unstable["cut"] = excerpt(snap(elements), elements, probe: 17)
    unstable["cut"]!["candidate"] = elements[17].candidate
}
sn["unstable_labels"] = unstable
// Fresh binding for the guard: an unchanged element reads to the same hash.
sn["fresh_amount_matches"] = HaejoLiveBinding.amount(epoch: E, scope: scope, index: 1, facts: base[1]) == s1.item(1)!.binding
sn["fresh_submit_matches"] = HaejoLiveBinding.submit(epoch: E, scope: scope, index: 2, facts: base[2], pairedIndex: 1, paired: base[1]) == s1.item(2)!.binding
var disabledNow = base[2]; disabledNow.enabled = false
sn["fresh_submit_disabled"] = HaejoLiveBinding.submit(epoch: E, scope: scope, index: 2, facts: disabledNow, pairedIndex: 1, paired: base[1]) == nil
var secureNow = base[1]; secureNow.subrole = "AXSecureTextField"
sn["fresh_amount_secure"] = HaejoLiveBinding.amount(epoch: E, scope: scope, index: 1, facts: secureNow) == nil
sn["fresh_submit_left_front"] = HaejoLiveBinding.submit(epoch: E, scope: withScope { $0.frontPID = 77 }, index: 2, facts: base[2], pairedIndex: 1, paired: base[1]) == nil
sn["fresh_amount_left_front"] = HaejoLiveBinding.amount(epoch: E, scope: withScope { $0.frontPID = 77 }, index: 1, facts: base[1]) == nil
sn["fresh_amount_window_behind"] = HaejoLiveBinding.amount(epoch: E, scope: withScope { $0.windowFront = false }, index: 1, facts: base[1]) == nil
var nowUnknown = base[1]; nowUnknown.ancestryUnknown = true
sn["fresh_amount_ancestry_unknown"] = HaejoLiveBinding.amount(epoch: E, scope: scope, index: 1, facts: nowUnknown) == nil
var navigated = base[2]; navigated.page = "http://127.0.0.1:8765/expense?next=1"
sn["fresh_submit_navigated"] = HaejoLiveBinding.submit(epoch: E, scope: scope, index: 2, facts: navigated, pairedIndex: 1, paired: base[1]) == nil
sn["index_changes_binding"] = HaejoLiveBinding.amount(epoch: E, scope: scope, index: 2, facts: base[1]) != s1.item(1)!.binding
do {
    let c = HaejoLiveConnection(epochs: HaejoLiveEpochs())
    var m = obs(); _ = c.admit(&m)
    c.snapshot = s1
    var release: [String: Any] = ["type": "release_targets"]
    _ = c.admit(&release)
    sn["release_spends_snapshot"] = c.snapshot == nil && !c.invalidated && c.currentEpoch == E && c.windowID == 7
    c.snapshot = s1
    var capture: [String: Any] = ["type": "capture", "target": "com.apple.Safari", "obs_id": "s1"]
    sn["unbound_capture"] = "\(c.admit(&capture))"
    sn["invalidate_spends_snapshot"] = c.snapshot == nil && c.invalidated
}
// Pointer: locate-only, inside the window, never part of a binding.
sn["pointer_accept"] = [CGPoint(x: 150, y: 150), CGPoint(x: 50, y: 150), CGPoint(x: CGFloat.nan, y: 150),
                        CGPoint(x: CGFloat.infinity, y: 1)].map { HaejoLivePointer.accept($0, window: window) != nil }
sn["pointer_bad_window"] = HaejoLivePointer.accept(CGPoint(x: 1, y: 1), window: CGRect(x: 0, y: 0, width: CGFloat.nan, height: 5)) != nil
var pointed = s1; pointed.pointer = CGPoint(x: 150.5, y: 160.25)
sn["pointer_wire"] = (pointed.wire!["pointer"] as? [Double]) ?? []
var pointedOut = s1; pointedOut.pointer = CGPoint(x: 5, y: 5)
sn["pointer_outside_absent"] = pointedOut.wire!["pointer"] == nil && s1.wire!["pointer"] == nil
sn["pointer_not_bound"] = pointed.items.map(\.binding) == s1.items.map(\.binding)
sn["pointer_over_false"] = HaejoLivePointer.sample(window: window) { _ in false } == nil
out["snapshot"] = sn

// ---------------------------------------------------------------- own Live panel
var ownUI: [String: Any] = [:]
final class Asked { var bundle: [Int32] = []; var build: [Int32] = [] }
func own(_ name: String, _ target: String, pid: Int32 = 501, bundle: String? = "open330.haejo.app",
         build: HaejoLiveOwnUI.Build = .live, asked: Asked = Asked()) -> String {
    let r = HaejoLiveOwnUI.refusal(name: name, target: target, pid: pid,
                                   bundleOf: { asked.bundle.append($0); return bundle },
                                   build: { asked.build.append($0); return build })
    guard let r else { return "go" }
    return "\(r["type"]!)/\(r["error"]!)/\(r["effect"]!)/\(r.count)"
}
ownUI["live_click"] = own("click", "open330.haejo.app")
ownUI["live_set_value"] = own("set_value", "open330.haejo.app")
ownUI["live_menu"] = own("menu", "open330.haejo.app")
ownUI["live_read"] = own("read", "open330.haejo.app")
ownUI["ordinary_click"] = own("click", "open330.haejo.app", build: .ordinary)
ownUI["unknown_click"] = own("click", "open330.haejo.app", build: .unknown)
ownUI["unreadable_process"] = own("click", "open330.haejo.app", bundle: nil)
ownUI["alias_case"] = own("click", "OPEN330.Haejo.App")
ownUI["alias_name"] = own("click", "Haejo")
ownUI["name_other_app"] = own("click", "Haejo", bundle: "com.example.haejo-notes")
ownUI["dev_preview"] = own("click", "open330.haejo.app.dev", bundle: "open330.haejo.app.dev")
do {
    let asked = Asked()
    ownUI["other_app"] = own("click", "com.apple.Safari", bundle: "com.apple.Safari", asked: asked)
    ownUI["other_app_lookups"] = asked.bundle.count + asked.build.count
    let pinned = Asked()
    _ = own("click", "open330.haejo.app", pid: 777, asked: pinned)
    ownUI["asked_pids"] = pinned.bundle + pinned.build
    let reading = Asked()
    _ = own("read", "open330.haejo.app", asked: reading)
    ownUI["read_lookups"] = reading.bundle.count + reading.build.count
}
ownUI["build"] = [nil, [:], ["NSMicrophoneUsageDescription": "Haejo Live listens"], ["NSMicrophoneUsageDescription": ""],
                  ["NSMicrophoneUsageDescription": 1], ["CFBundleName": "Haejo"]]
    .map { (info: [String: Any]?) -> String in "\(HaejoLiveOwnUI.build(info: info))" }
out["own_ui"] = ownUI

// ---------------------------------------------------------------- guard
final class Flag { var value = false }
var gd: [String: Any] = [:]
func guardWith(stopped: Bool = false, gone: Bool = false, expired: Bool = false, epoch: String? = E, obs: Bool = true,
               scopeOK: Bool = true, front: Bool = true, fresh: String? = B, duringRead: (() -> Void)? = nil,
               stopFlag: Flag? = nil, goneFlag: Flag? = nil, frontLost: Flag? = nil, scopeLost: Flag? = nil,
               reads: UnsafeMutablePointer<Int>? = nil) -> String {
    let g = HaejoLiveGuard(stopped: { stopped || (stopFlag?.value ?? false) }, callerGone: { gone || (goneFlag?.value ?? false) },
                           expired: { expired }, currentEpoch: { epoch },
                           observationCurrent: { obs }, scopeCurrent: { scopeOK && !(scopeLost?.value ?? false) },
                           foreground: { front && !(frontLost?.value ?? false) },
                           freshBinding: { reads?.pointee += 1; duringRead?(); return fresh })
    return g.problem(epoch: E, binding: B) ?? "ok"
}
// The default is not "in front": a guard built without it refuses.
gd["foreground_default"] = HaejoLiveGuard(stopped: { false }, callerGone: { false }, currentEpoch: { E },
    observationCurrent: { true }, scopeCurrent: { true }, freshBinding: { B }).problem(epoch: E, binding: B) ?? "ok"
let frontDuring = Flag()
gd["front_lost_during_read"] = guardWith(duringRead: { frontDuring.value = true }, frontLost: frontDuring)
let scopeDuring = Flag()
gd["scope_lost_during_read"] = guardWith(duringRead: { scopeDuring.value = true }, scopeLost: scopeDuring)
gd["ok"] = guardWith()
gd["stopped"] = guardWith(stopped: true, gone: true, epoch: nil)
gd["disconnected"] = guardWith(gone: true, epoch: nil)
gd["expired"] = guardWith(expired: true)
gd["epoch_invalidated"] = guardWith(epoch: nil)
gd["epoch_other"] = guardWith(epoch: E2)
gd["obs_stale"] = guardWith(obs: false)
gd["scope_changed"] = guardWith(scopeOK: false)
gd["foreground_changed"] = guardWith(front: false)
gd["value_changed"] = guardWith(fresh: String(repeating: "c", count: 64))
gd["unreadable"] = guardWith(fresh: nil)
var reads = 0
_ = withUnsafeMutablePointer(to: &reads) { guardWith(stopped: true, reads: $0) }
gd["stopped_reads_nothing"] = reads
// Penultimate: the stop or the caller's exit lands during the slow AX read.
let stopDuring = Flag()
gd["stop_during_read"] = guardWith(duringRead: { stopDuring.value = true }, stopFlag: stopDuring)
let goneDuring = Flag()
gd["gone_during_read"] = guardWith(duringRead: { goneDuring.value = true }, goneFlag: goneDuring)
// A read cut short by the stop (nil) still reports the stop.
let stopCut = Flag()
gd["stop_cuts_read"] = guardWith(fresh: nil, duringRead: { stopCut.value = true }, stopFlag: stopCut)
let goneCut = Flag()
gd["gone_cuts_read"] = guardWith(fresh: nil, duringRead: { goneCut.value = true }, goneFlag: goneCut)
let stopMismatch = Flag()
gd["stop_during_changed_read"] = guardWith(fresh: String(repeating: "c", count: 64), duringRead: { stopMismatch.value = true },
                                           stopFlag: stopMismatch)
let conn = HaejoLiveConnection(epochs: HaejoLiveEpochs())
var bindMsg = obs(); _ = conn.admit(&bindMsg)
let live = HaejoLiveGuard(stopped: { false }, callerGone: { false }, currentEpoch: { conn.currentEpoch },
                          observationCurrent: { true }, scopeCurrent: { true }, foreground: { true }, freshBinding: { B })
gd["connection_live"] = live.problem(epoch: E, binding: B) ?? "ok"
let closing = HaejoLiveGuard(stopped: { false }, callerGone: { false }, currentEpoch: { conn.currentEpoch },
                             observationCurrent: { true }, scopeCurrent: { true }, foreground: { true },
                             freshBinding: { conn.invalidate(); return B })
gd["closed_during_read"] = closing.problem(epoch: E, binding: B) ?? "ok"
gd["connection_closed"] = live.problem(epoch: E, binding: B) ?? "ok"
out["guard"] = gd

// ---------------------------------------------------------------- context and ancestry
var cx: [String: Any] = [:]
func routed(_ msg: [String: Any], _ inFlight: HaejoLiveContext?) -> String {
    let (route, context) = HaejoLiveContext.route(msg, inFlight: inFlight)
    switch route {
    case .ordinary: return context == nil ? "ordinary" : "ordinary+context"
    case .live: return context == nil ? "live-without-context" : "live"
    case .refused(let code): return "refused:" + code
    }
}
do {
    let c = HaejoLiveConnection(epochs: HaejoLiveEpochs())
    var m = obs(); _ = c.admit(&m)
    let request = HaejoLiveRequest(epoch: E, pid: 42, target: "com.apple.Safari", binding: nil, action: nil)
    let ctx = HaejoLiveContext(c, request), other = HaejoLiveContext(c, request)
    let key = HaejoLiveContext.key
    cx["plain_idle"] = routed(["type": "observe"], nil)
    cx["plain_while_live"] = routed(["type": "observe"], ctx)
    cx["ping_while_live"] = routed(["type": "ping"], ctx)
    cx["marked_observe"] = routed(["type": "observe", key: ctx], ctx)
    cx["marked_act"] = routed(["type": "act", key: ctx], ctx)
    cx["marked_capture"] = routed(["type": "capture", key: ctx], ctx)
    cx["foreign_marker"] = routed(["type": "observe", key: other], ctx)
    cx["marker_not_in_flight"] = routed(["type": "observe", key: ctx], nil)
    cx["json_marker"] = routed(["type": "observe", key: ["epoch": E]], ctx)
    cx["string_marker"] = routed(["type": "observe", key: "x"], nil)
    // A client cannot bring its own marker: admit refuses the key outright.
    var forged: [String: Any] = ["type": "observe", "target": "x", key: "x"]
    cx["admit_forged"] = "\(HaejoLiveConnection(epochs: HaejoLiveEpochs()).admit(&forged))"
    var forgedLive = obs(extra: [key: ["a": 1]])
    cx["admit_forged_live"] = "\(HaejoLiveConnection(epochs: HaejoLiveEpochs()).admit(&forgedLive))"
    let flight = HaejoLiveInFlight()
    var inside = false
    let value = flight.serving(ctx) { () -> Int in inside = flight.current === ctx; return 7 }
    cx["in_flight"] = [inside, flight.current == nil, value == 7]
}
typealias St = HaejoLiveAncestry.Step
func anc(_ steps: [St]) -> String {
    switch HaejoLiveAncestry.evaluate(steps) {
    case .native: return "native"
    case .unknown: return "unknown"
    case .web(let area, let top): return "web:\(area):\(top ? "top" : "nested")"
    }
}
let field_ = St.node(role: "AXTextField", scopedWindow: false)
let group_ = St.node(role: "AXGroup", scopedWindow: false)
let area_ = St.node(role: "AXWebArea", scopedWindow: false)
let win_ = St.node(role: "AXWindow", scopedWindow: true)
let app_ = St.node(role: "AXApplication", scopedWindow: false)
let top_ = St.end(appRoot: true)
var an: [String: String] = [:]
an["native"] = anc([field_, group_, win_, app_, top_])
an["web"] = anc([field_, group_, area_, group_, win_, app_, top_])
an["nested"] = anc([field_, area_, group_, area_, win_, app_, top_])
an["role_unreadable"] = anc([field_, St.node(role: nil, scopedWindow: false), win_, app_, top_])
an["parent_failed"] = anc([field_, group_, St.failed])
an["parent_failed_in_web"] = anc([field_, area_, St.failed])
an["no_window"] = anc([field_, group_, St.node(role: "AXWindow", scopedWindow: false), app_, top_])
an["other_window_role"] = anc([field_, St.node(role: "AXSheet", scopedWindow: true), app_, top_])
an["not_app_root"] = anc([field_, win_, St.end(appRoot: false)])
an["top_too_early"] = anc([field_, group_, St.end(appRoot: true)])
an["no_end"] = anc([field_, win_, app_])
an["area_above_window"] = anc([field_, win_, area_, app_, top_])
an["steps_after_end"] = anc([field_, win_, app_, top_, group_])
an["empty"] = anc([])
cx["ancestry"] = an

// The bounded path read, on a fake tree and a fake clock (no AX at all).
// Nodes: 0 app, 1 window, 10 field, 11 group, 12 web area, 13 scroll area, 14 group.
final class FakeAX {
    var now = 0.0
    var parent: [Int: Int] = [10: 11, 11: 12, 12: 13, 13: 14, 14: 1, 1: 0]
    var role: [Int: String] = [0: "AXApplication", 1: "AXWindow", 10: "AXTextField", 11: "AXGroup",
                               12: "AXWebArea", 13: "AXScrollArea", 14: "AXGroup"]
    var stepCost = 0.01, pageCost = 0.01, frameCost = 0.01
    var failing: Set<Int> = []
    var scrollFrame: CGRect? = CGRect(x: 100, y: 180, width: 800, height: 520)
    var pageValue: String? = "http://127.0.0.1:8765/expense"
    var stopAfterSteps: Int? = nil
    /// Per scroll area: its own frame (nil inside: unreadable) and read cost.
    var frames: [Int: CGRect?] = [:]
    var frameCosts: [Int: Double] = [:]
    var stopAfterFrames: Int? = nil
    var reads: [String] = []
    var frameNodes: [Int] = []
    var budgets: [Float] = []
    var steps: Int { reads.filter { $0.hasPrefix("step") }.count }
    var reader: HaejoLiveAncestry.Reader<Int> {
        HaejoLiveAncestry.Reader(
            step: { node, t in
                self.reads.append("step\(node)"); self.budgets.append(t); self.now += self.stepCost
                if self.failing.contains(node) { return (self.role[node], .failed) }
                if let up = self.parent[node] { return (self.role[node], .parent(up)) }
                return (self.role[node], .top)
            },
            isWindow: { $0 == 1 }, same: { $0 == $1 }, identity: { $0 + 1000 },
            page: { _, t in self.reads.append("page"); self.budgets.append(t); self.now += self.pageCost; return self.pageValue },
            frame: { node, t in
                self.reads.append("frame"); self.frameNodes.append(node); self.budgets.append(t)
                self.now += self.frameCosts[node] ?? self.frameCost
                if let own = self.frames[node] { return own }
                return self.scrollFrame
            })
    }
    func run(deadline: Double = 2, start: Int = 10) -> HaejoLiveFacts {
        var f = HaejoLiveFacts(); f.role = "AXTextField"; f.description = "금액"; f.identifier = "haejo-live-k1-amount"
        f.frame = CGRect(x: 200, y: 200, width: 120, height: 24); f.enabled = true; f.valueSettable = true; f.value = ""
        HaejoLiveAncestry.context(&f, from: start, reader: reader, now: { self.now }, deadline: deadline,
                                  stopped: { (self.stopAfterSteps.map { self.steps >= $0 } ?? false)
                                      || (self.stopAfterFrames.map { self.frameNodes.count >= $0 } ?? false) })
        return f
    }
}
func viewportName(_ v: HaejoLiveViewport) -> String {
    switch v { case .none: return "none"; case .unknown: return "unknown"
    case .known(let r): return "known:" + HaejoLive.rect(r).map(String.init).joined(separator: ",") }
}
func described(_ f: HaejoLiveFacts, _ ax: FakeAX) -> [String: Any] {
    ["unknown": f.ancestryUnknown, "web": f.web, "top": f.webTopLevel, "area": f.webArea, "page": f.page ?? "",
     "viewport": viewportName(f.viewport), "native_viewport": f.nativeViewport, "frame_nodes": ax.frameNodes,
     "reads": ax.reads, "elapsed": ax.now.isFinite ? ax.now : -1,
     "max_budget": Double(ax.budgets.max() ?? 0), "last_budget": Double(ax.budgets.last ?? 0),
     "bound": HaejoLiveBinding.amount(epoch: E, scope: scope, index: 0, facts: f) != nil,
     "complete": snap([f]).complete]
}
var rd: [String: Any] = [:]
do { let ax = FakeAX(); rd["web"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.parent = [10: 11, 11: 1, 1: 0]; rd["native"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.role[13] = "AXGroup"; rd["web_no_scroll_area"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.parent = [10: 12, 12: 14, 14: 13, 13: 1, 1: 0]; rd["scroll_area_not_direct"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.parent = [10: 12, 12: 11, 11: 13, 13: 1, 1: 0]; ax.role[11] = "AXWebArea"
     rd["nested_with_scroll"] = described(ax.run(), ax) }
// Slow: every step takes 0.3 s against a 1 s budget.
do { let ax = FakeAX(); ax.stepCost = 0.3; rd["slow"] = described(ax.run(deadline: 1), ax) }
// The last step starts in time and ends late.
do { let ax = FakeAX(); ax.stepCost = 0.1; rd["late_step"] = described(ax.run(deadline: 0.55), ax) }
do { let ax = FakeAX(); ax.failing = [14]; rd["failed"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.parent[14] = 11; rd["cyclic"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.parent[1] = 1; rd["window_self_parent"] = described(ax.run(), ax) }
do {
    let ax = FakeAX(); ax.parent = [:]
    for i in 100..<200 { ax.parent[i] = i + 1; ax.role[i] = "AXGroup" }
    rd["deep"] = described(ax.run(start: 100), ax)
}
do { let ax = FakeAX(); ax.stopAfterSteps = 2; rd["stopped"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.now = 5; rd["past_deadline"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.now = Double.nan; rd["nan_clock"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.pageCost = 3; rd["page_late"] = described(ax.run(), ax) }
// The walk ends exactly at the deadline: no page read is started.
do { let ax = FakeAX(); ax.stepCost = 0.1; rd["no_time_for_page"] = described(ax.run(deadline: 0.7), ax) }
do { let ax = FakeAX(); ax.frameCost = 3; rd["frame_late"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.stepCost = 0.1; ax.pageCost = 0.05; rd["no_time_for_frame"] = described(ax.run(deadline: 0.75), ax) }
do { let ax = FakeAX(); ax.scrollFrame = nil; rd["frame_unreadable"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.scrollFrame = CGRect(x: 0, y: 0, width: 0.2, height: 0.2); rd["frame_empty"] = described(ax.run(), ax) }
do { let ax = FakeAX(); ax.stopAfterSteps = 7; rd["stopped_before_page"] = described(ax.run(), ax) }
// Every scroll area between the element and the pinned window, on the path
// already read, clips: inside the page (15), around it (13) or native (16).
func nestedWeb(_ inner: CGRect?) -> FakeAX {
    let ax = FakeAX(); ax.role[15] = "AXScrollArea"; ax.parent = [10: 15, 15: 11, 11: 12, 12: 13, 13: 14, 14: 1, 1: 0]
    ax.frames[15] = .some(inner); return ax
}
func nativeScroll(_ inner: CGRect?, nested: Bool = false) -> FakeAX {
    let ax = FakeAX(); ax.role[16] = "AXScrollArea"; ax.role[17] = "AXGroup"
    ax.parent = nested ? [10: 16, 16: 17, 17: 13, 13: 1, 1: 0] : [10: 16, 16: 11, 11: 1, 1: 0]
    ax.frames[16] = .some(inner); return ax
}
let INNER = CGRect(x: 150, y: 190, width: 500, height: 300)
let SHIFTED = CGRect(x: 250, y: 190, width: 500, height: 300)
let FAR = CGRect(x: 1000, y: 1000, width: 50, height: 50)
do { let ax = nestedWeb(INNER); rd["nested_inside"] = described(ax.run(), ax) }
do { let ax = nestedWeb(CGRect(x: 0, y: 0, width: 2000, height: 2000)); rd["nested_outer_tighter"] = described(ax.run(), ax) }
do { let ax = nestedWeb(SHIFTED); rd["nested_clips_field"] = described(ax.run(), ax) }
do { let ax = nestedWeb(FAR); rd["nested_disjoint"] = described(ax.run(), ax) }
do { let ax = nestedWeb(CGRect(x: 900, y: 180, width: 100, height: 100)); rd["nested_touching"] = described(ax.run(), ax) }
do { let ax = nestedWeb(nil); rd["nested_inner_unreadable"] = described(ax.run(), ax) }
do { let ax = nestedWeb(CGRect(x: 0, y: 0, width: 0.2, height: 0.2)); rd["nested_inner_invalid"] = described(ax.run(), ax) }
do { let ax = nestedWeb(INNER); ax.scrollFrame = nil; rd["nested_outer_unreadable"] = described(ax.run(), ax) }
do { let ax = nestedWeb(INNER); ax.frameCosts[13] = 3; rd["nested_outer_late"] = described(ax.run(), ax) }
// Eight steps of 0.1 s, the page and the inner frame 0.05 s each: nothing left for the outer.
do { let ax = nestedWeb(INNER); ax.stepCost = 0.1; ax.pageCost = 0.05; ax.frameCost = 0.05
     rd["nested_no_time_for_outer"] = described(ax.run(deadline: 0.9), ax) }
// The same clock with a little left: each frame gets only what remains.
do { let ax = nestedWeb(INNER); ax.stepCost = 0.1; ax.pageCost = 0.05; ax.frameCost = 0.05
     rd["nested_budgets"] = described(ax.run(deadline: 0.97), ax) }
do { let ax = nestedWeb(INNER); ax.stopAfterFrames = 1; rd["nested_stopped_between"] = described(ax.run(), ax) }
do { let ax = nestedWeb(INNER); ax.stopAfterFrames = 2; rd["nested_stopped_after_last"] = described(ax.run(), ax) }
// The scroll areas leave exactly the field's own frame: still visible.
do { let ax = nestedWeb(CGRect(x: 200, y: 200, width: 120, height: 24)); rd["exact_visible"] = described(ax.run(), ax) }
do { let ax = nativeScroll(INNER); rd["native_scroll"] = described(ax.run(), ax) }
do { let ax = nativeScroll(SHIFTED); rd["native_scroll_clips"] = described(ax.run(), ax) }
do { let ax = nativeScroll(INNER, nested: true); rd["native_nested_inside"] = described(ax.run(), ax) }
do { let ax = nativeScroll(FAR, nested: true); rd["native_nested_disjoint"] = described(ax.run(), ax) }
do { let ax = nativeScroll(nil); rd["native_scroll_unreadable"] = described(ax.run(), ax) }
do { let ax = nativeScroll(INNER); ax.frameCosts[16] = 3; rd["native_scroll_late"] = described(ax.run(), ax) }
do { let ax = nativeScroll(INNER); ax.stopAfterFrames = 1; rd["native_scroll_stopped"] = described(ax.run(), ax) }
// A scroll area above the pinned window is not between it and the element.
do { let ax = FakeAX(); ax.role[18] = "AXScrollArea"; ax.parent = [10: 11, 11: 1, 1: 18, 18: 0]
     rd["scroll_above_window"] = described(ax.run(), ax) }
rd["budget"] = [HaejoLiveAncestry.budget(now: 0, deadline: 2), HaejoLiveAncestry.budget(now: 1.9, deadline: 2),
                HaejoLiveAncestry.budget(now: 2, deadline: 2), HaejoLiveAncestry.budget(now: 3, deadline: 2),
                HaejoLiveAncestry.budget(now: Double.nan, deadline: 2), HaejoLiveAncestry.budget(now: 0, deadline: Double.infinity)]
    .map { $0.map { Double($0) } ?? -1 }
cx["read"] = rd

// The page's visible area, judged against what the path showed.
var vp: [String: [String]] = [:]
let VIEW = CGRect(x: 100, y: 180, width: 800, height: 520)
func viewed(_ f: HaejoLiveFacts, _ v: HaejoLiveViewport) -> HaejoLiveFacts { var g = f; g.viewport = v; return g }
func shown(_ elements: [HaejoLiveFacts]) -> [String] {
    let s = snap(elements); return [s.complete ? "complete" : "partial"] + kinds(s)
}
vp["none_ok"] = shown([A, S])
vp["inside"] = shown([viewed(A, .known(VIEW)), viewed(S, .known(VIEW))])
do { var a = viewed(A, .known(VIEW)); a.frame = CGRect(x: 500, y: 110, width: 160, height: 24); vp["under_toolbar"] = shown([a, viewed(S, .known(VIEW))]) }
do { var a = viewed(A, .known(VIEW)); a.frame = CGRect(x: 500, y: 170, width: 160, height: 24); vp["straddling"] = shown([a, viewed(S, .known(VIEW))]) }
do { let short = CGRect(x: 100, y: 180, width: 800, height: 480)  // a bar along the window's bottom
     var a = viewed(A, .known(short)); a.frame = CGRect(x: 500, y: 670, width: 160, height: 24)
     vp["below_viewport_in_window"] = shown([a, viewed(S, .known(short))]) }
do { var a = viewed(A, .known(VIEW)); a.frame = CGRect(x: 100, y: 180, width: 800, height: 520); vp["edge_inside"] = shown([a]) }
vp["unknown"] = shown([viewed(A, .unknown), viewed(S, .unknown)])
vp["unknown_button_only"] = shown([A, viewed(S, .unknown)])
vp["mismatched"] = shown([viewed(A, .known(CGRect(x: 0, y: 0, width: 2000, height: 2000))), S])
vp["invalid"] = shown([viewed(A, .known(CGRect(x: CGFloat.nan, y: 0, width: 10, height: 10))), S])
do { var s = viewed(S, .known(VIEW)); s.frame = CGRect(x: 200, y: 150, width: 80, height: 24); vp["submit_clipped"] = shown([viewed(A, .known(VIEW)), s]) }
// Native fields take no viewport; a native claim of one is not page evidence.
vp["native"] = shown([field("haejo-live-k1-amount", value: "5000", onPage: false)])
vp["native_with_viewport"] = shown([viewed(field("haejo-live-k1-amount", value: "5000", onPage: false), .known(VIEW))])
// A clipped non-candidate is withheld from the excerpt; the rows still bind.
do { var b = viewed(button("other", title: "Elsewhere"), .known(VIEW)); b.frame = CGRect(x: 200, y: 110, width: 80, height: 24)
     vp["non_candidate_clipped"] = shown([A, S, b]) }
// What the bounded read yields feeds the same rule.
do { let ax = FakeAX(); var a = ax.run(); a.value = "5000"; var s = S; s.viewport = a.viewport; s.webArea = a.webArea
     vp["read_web"] = shown([a, s]) }
do { let ax = FakeAX(); ax.scrollFrame = nil; var a = ax.run(); a.value = "5000"; vp["read_unreadable"] = shown([a, S]) }
// Nested clips, as read, judged in a snapshot: no item gains a binding.
func readPair(_ ax: FakeAX) -> [String] {
    var a = ax.run(); a.value = "5000"; var s = S; s.viewport = a.viewport; s.webArea = a.webArea
    return shown([a, s])
}
vp["read_nested_inside"] = readPair(nestedWeb(INNER))
vp["read_nested_clipped"] = readPair(nestedWeb(SHIFTED))
vp["read_nested_disjoint"] = readPair(nestedWeb(FAR))
do { var a = nativeScroll(INNER).run(); a.value = "5000"; vp["read_native_scroll"] = shown([a]) }
do { var a = nativeScroll(SHIFTED).run(); a.value = "5000"; vp["read_native_clipped"] = shown([a]) }
// Native and web clips do not mix: a natively read clip claimed for a page,
// a page clip claimed as native, or the native mark with no viewport.
do { var a = nativeScroll(INNER).run(); a.value = "5000"; web(&a); vp["native_clip_as_web"] = shown([a]) }
do { var a = nestedWeb(INNER).run(); a.value = "5000"; a.web = false; a.webTopLevel = false; a.webArea = 0; a.page = nil
     vp["web_clip_as_native"] = shown([a]) }
do { var a = field("haejo-live-k1-amount", value: "5000", onPage: false); a.nativeViewport = true
     vp["native_mark_without_viewport"] = shown([a]) }
// Label parity in a snapshot: decomposed binds like composed; a spaced label is no candidate.
vp["decomposed_label"] = shown([field("haejo-live-k1-amount", label: decomposed, value: "5000")])
vp["spaced_label"] = shown([field("haejo-live-k1-amount", label: "식비 금 액", value: "5000")])
cx["viewport"] = vp
out["context"] = cx

// ---------------------------------------------------------------- dispatch
final class Rec { var events: [String] = []; var value = "" }
func run(_ action: HaejoLiveAction, recheckFailsAt: Int? = nil, writeResult: AXError = .success, pressResult: AXError = .success,
         lands: Bool = true, needsFocus: Bool = false, focused: Bool = false, focusWorks: Bool = true,
         exact: Bool = true, exactUntil: Int? = nil, activated: Bool = false, activatedAt: Int? = nil) -> [String: Any] {
    let rec = Rec()
    var checks = 0, exacts = 0, activations = 0
    var isFocused = focused
    let io = HaejoLiveIO(
        recheck: {
            checks += 1; rec.events.append("recheck")
            if let n = recheckFailsAt, checks >= n { return "aborted_by_user" }
            return nil
        },
        needsFocus: needsFocus,
        isFocused: { isFocused },
        focusQuietly: { rec.events.append("focus"); if focusWorks { isFocused = true }; return focusWorks },
        focusIsExact: {
            exacts += 1; rec.events.append("exact")
            if let n = exactUntil, exacts > n { return false }
            return exact && isFocused
        },
        activated: { activations += 1; return activated || (activatedAt.map { activations >= $0 } ?? false) },
        write: { v in rec.events.append("write"); if lands && writeResult == .success { rec.value = v }; return writeResult },
        read: { rec.events.append("read"); return rec.value },
        press: { rec.events.append("press"); return pressResult },
        settle: { _, done in done() })
    var r = HaejoLiveDispatch.perform(action, epoch: E, obsID: "s1", io: io)
    r["events"] = rec.events
    r["writes"] = rec.events.filter { $0 == "write" }.count
    r["presses"] = rec.events.filter { $0 == "press" }.count
    return r
}
let setA = HaejoLiveAction.setAmount(index: 1, digits: "12000")
let pressS = HaejoLiveAction.press(index: 2)
var dp: [String: Any] = [:]
dp["set_ok"] = run(setA)
dp["set_unverified"] = run(setA, lands: false)
dp["set_stopped"] = run(setA, recheckFailsAt: 1)
dp["set_timeout"] = run(setA, writeResult: .cannotComplete)
dp["set_unsupported"] = run(setA, writeResult: .actionUnsupported)
dp["set_failure"] = run(setA, writeResult: .failure)
dp["press_ok"] = run(pressS)
dp["press_stopped"] = run(pressS, recheckFailsAt: 1)
dp["press_timeout"] = run(pressS, pressResult: .cannotComplete)
dp["press_unsupported"] = run(pressS, pressResult: .actionUnsupported)
dp["web_focus_ok"] = run(setA, needsFocus: true)
dp["web_already_focused"] = run(setA, needsFocus: true, focused: true)
dp["web_focus_unavailable"] = run(setA, needsFocus: true, focusWorks: false)
dp["web_focus_activated"] = run(setA, needsFocus: true, activated: true)
dp["web_activated_before_write"] = run(setA, needsFocus: true, activatedAt: 2)
dp["web_focus_elsewhere"] = run(setA, needsFocus: true, exact: false)
dp["web_focused_elsewhere"] = run(setA, needsFocus: true, focused: true, exact: false)
dp["web_focus_taken_before_write"] = run(setA, needsFocus: true, exactUntil: 1)
dp["web_stopped_before_focus"] = run(setA, recheckFailsAt: 1, needsFocus: true)
dp["web_stopped_after_focus"] = run(setA, recheckFailsAt: 2, needsFocus: true)
out["dispatch"] = dp

print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
'''


class _Harness:
    result = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            compiler = swiftc()
            if compiler is None:
                cls.error = 'swiftc unavailable'
                return None
            with tempfile.TemporaryDirectory(prefix='haejo-live-helper-') as folder:
                folder = Path(folder)
                shutil.copy(HELPER / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                (folder / 'main.swift').write_text(HARNESS)
                built = subprocess.run([compiler, '-target', TARGET, *sdk_args(), str(folder / 'LiveDirective.swift'),
                                        str(folder / 'main.swift'), '-o', str(folder / 'harness')],
                                       capture_output=True, text=True, timeout=300)
                if built.returncode != 0:
                    cls.error = built.stderr[-4000:]
                    return None
                ran = subprocess.run([str(folder / 'harness')], capture_output=True, text=True, timeout=60)
                if ran.returncode != 0:
                    cls.error = ran.stderr[-4000:]
                    return None
                cls.result = json.loads(ran.stdout)
        return cls.result


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveHelperRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _Harness.get()
        if cls.r is None:
            raise AssertionError('harness failed: ' + str(_Harness.error))

    # ---- wire values
    def test_epoch_binding_and_numbers_are_strict(self):
        r = self.r
        self.assertEqual([True, False, False, False], r['epoch'])
        self.assertFalse(r['epoch_nonstring'])
        self.assertEqual([True, False, False], r['binding'])
        self.assertEqual(['1', '999999999999', '-', '-', '-', '-', '-', '-', '-', '-', '-', '-', '-'], r['digits'],
                         'only 1-12 ASCII digits, positive and canonical')
        self.assertEqual([3, -1, -1, -1], r['whole'])

    def test_labels_and_fixture_identifiers(self):
        r = self.r
        self.assertEqual([True, True, True, True, False, False], r['amount_label'])
        # decomposed differs in scalars, yet is the same (and a stable) label;
        # fullwidth upper/lower, '금 액', '식비 금 액' and '金額' are not amounts
        self.assertEqual([True, True, True, False, False, False, False, False], r['amount_label_parity'])
        self.assertEqual([True, True, True, True, False, False], r['submit_label'])
        self.assertEqual(['abc1:amount', 'abc1:submit', '-', '-', '-', '-', '-'], r['fixture'])
        self.assertEqual('a b c ' + 'x' * 4, r['display'])

    def test_fixture_page_is_exactly_the_local_expense_address(self):
        self.assertEqual([True, True, True] + [False] * 21, self.r['fixture_page'])

    def test_web_amount_page_must_be_a_plain_address(self):
        self.assertEqual([True, True, False, False, False, False, False, False], self.r['bound_page'])

    def test_labels_must_be_stable_and_identifiers_authored(self):
        self.assertEqual([True, True, False, False, False, False, False, False], self.r['stable_label'])
        self.assertEqual([True, True, True, False, False, False, False, False, True, False, False, False, False],
                         self.r['stable_identifier'])

    def test_frames_never_trap_or_mislead(self):
        self.assertEqual([True, False, False, False, False], self.r['valid_frame'])
        self.assertEqual([[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [10, -21, 4, 4]], self.r['rect_safe'])

    # ---- admission: epoch, scope, no downgrade, one act
    def test_binding_a_connection_strips_live_fields(self):
        a = self.r['admission']
        self.assertEqual('ordinary', a['ping_unbound']['result'])
        self.assertEqual('live', a['bind']['result'])
        self.assertEqual(42, a['bind']['pid'])
        self.assertFalse(any(k.startswith('live') for k in a['bind']['keys']), a['bind']['keys'])
        self.assertEqual('ordinary', a['ping_bound']['result'])
        self.assertEqual('live', a['observe_again']['result'], 'fresh observations stay allowed')

    def test_release_targets_keeps_epoch_pins_and_spent_act(self):
        a = self.r['admission']
        s = self.r['snapshot']
        self.assertEqual('ordinary', a['task_release_bound']['result'])
        self.assertEqual('ordinary', a['release_bound']['result'])
        self.assertFalse(a['release_bound']['invalidated'])
        self.assertEqual(EPOCH, a['release_bound']['epoch_now'])
        self.assertEqual('live', a['observe_after_release']['result'], 're-observe on the same window')
        self.assertTrue(s['release_spends_snapshot'])
        self.assertEqual('ordinary', a['spent_release']['result'])
        self.assertTrue(a['spent_release']['act_used'])
        self.assertEqual('live', a['spent_observe']['result'])
        self.assertEqual('refused:live_act_already_used', a['spent_act']['result'])
        self.assertEqual('refused:live_scope_changed', a['observe_other_window']['result'])
        self.assertEqual('refused:live_scope_changed', a['act_other_window']['result'])
        self.assertEqual([True, True, False], a['pin'], 'process instance pinned by the first look')
        self.assertFalse(a['pin_unbound'])

    def test_no_downgrade_and_invalidation_is_final(self):
        a = self.r['admission']
        s = self.r['snapshot']
        self.assertEqual('refused:live_downgrade_refused', a['downgrade']['result'])
        self.assertTrue(a['downgrade']['invalidated'])
        self.assertEqual('refused:live_connection_invalidated', a['after_invalid']['result'])
        self.assertEqual('refused:live_mixed_connection', a['mixed_then_live']['result'])
        self.assertEqual('refused("live_downgrade_refused")', s['unbound_capture'])
        self.assertTrue(s['invalidate_spends_snapshot'])
        self.assertTrue(a['ordinary_untouched'], 'ordinary requests pass through unchanged')

    def test_epochs_are_never_reused_and_stale_epochs_end_the_connection(self):
        a = self.r['admission']
        self.assertEqual('refused:live_epoch_reused', a['reused_epoch']['result'])
        self.assertEqual('live', a['stale_bind']['result'])
        self.assertEqual('refused:live_epoch_stale', a['stale_epoch']['result'])
        self.assertTrue(a['stale_epoch']['invalidated'])
        self.assertEqual('refused:live_epoch_stale', a['act_stale_epoch']['result'])
        self.assertEqual('refused:live_scope_changed', a['act_other_pid']['result'])
        self.assertEqual('refused:live_scope_changed', a['act_other_target']['result'])

    def test_session_expires(self):
        a = self.r['admission']
        self.assertEqual('live', a['before_expiry']['result'])
        self.assertEqual('nil', a['at_expiry_epoch'])
        self.assertEqual('refused:live_session_expired', a['at_expiry']['result'])
        self.assertTrue(a['at_expiry']['invalidated'])
        self.assertTrue(a['nan_clock_expired'], 'an unreadable clock is expiry, not forever')

    def test_only_the_two_action_shapes_with_a_binding_and_no_authority_flags(self):
        a = self.r['admission']
        self.assertEqual('live', a['act_set']['result'])
        self.assertIn('setAmount(index: 3, digits: "12000")', a['act_set']['action'])
        self.assertEqual('b' * 64, a['act_set']['binding'])
        self.assertEqual('live', a['act_click']['result'])
        for key in ('act_leading_zero', 'act_text', 'act_type_text', 'act_key', 'act_point', 'act_click_point',
                    'act_paste', 'act_route', 'act_bool_index'):
            self.assertEqual('refused:live_action_not_allowed', a[key]['result'], key)
            self.assertTrue(a[key]['invalidated'], key)
        for key in ('act_submit_authorized', 'act_coordinate', 'act_window_input', 'act_sensitive', 'act_set_deadline'):
            self.assertEqual('refused:live_request_invalid', a[key]['result'], key)
        self.assertEqual('refused:live_binding_incomplete', a['act_no_binding']['result'])
        self.assertEqual('refused:live_binding_incomplete', a['act_bad_binding']['result'])
        self.assertEqual('refused:live_act_already_used', a['act_second']['result'])
        self.assertEqual('refused:live_requires_observation', a['act_before_observe']['result'])

    def test_malformed_live_requests_fail_closed(self):
        a = self.r['admission']
        for key in ('no_scope', 'bool_scope', 'fraction_scope', 'no_pid', 'bool_pid', 'zero_pid'):
            self.assertEqual('refused:live_binding_incomplete', a[key]['result'], key)
        self.assertEqual('refused:live_request_invalid', a['observe_with_binding']['result'])
        self.assertEqual('refused:live_field_invalid', a['stray_field']['result'])
        self.assertEqual('refused:live_request_invalid', a['reveal']['result'])
        self.assertEqual('refused:live_request_invalid', a['continuation']['result'])
        self.assertEqual('refused:live_request_not_allowed', a['capture']['result'])

    # ---- snapshot and binding
    def test_only_explicit_amount_and_paired_submit_are_bound(self):
        s = self.r['snapshot']
        self.assertTrue(s['complete'])
        self.assertEqual(['1:amount:B:5000', '2:submit:B:', '4:-::', '5:-::', '6:-::', '7:-::', '8:-::',
                          '9:-::', '10:-::', '11:-::', '14:-::', '15:-::', '16:-::', '17:-::', '18:-::'], s['kinds'])

    def test_unstable_candidate_labels_never_bind_or_renumber(self):
        u = self.r['snapshot']['unstable_labels']
        baseline_rows = [1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18]
        # A bidi control in an amount label: the field is still counted as an
        # amount by the label the wire carries, so the rows stay as they are,
        # yet that field itself never binds and its control never reaches the wire.
        bidi = u['bidi']
        self.assertTrue(bidi['candidate'])
        self.assertTrue(bidi['complete'])
        self.assertEqual(['1:amount:B:5000', '2:submit:B:', '4:-::', '5:-::', '6:-::', '7:-::', '8:-::',
                          '9:-::', '10:-::', '11:-::', '14:-::', '15:-::', '16:-::', '17:-::', '18:-::'], bidi['kind_rows'])
        self.assertEqual(baseline_rows, bidi['indices'])
        self.assertTrue(bidi['keep_index'])
        wire = json.loads(bidi['wire_json'])
        row = next(i for i in wire['items'] if i['index'] == 17)
        self.assertEqual(('bidi', '', ''), (row['identifier'], row['binding'], row['value']))
        self.assertEqual('금액 ', row['label'], 'the bidi control is replaced on the wire')
        self.assertNotIn('\u202e', bidi['wire_json'])
        self.assertNotIn('\\u202e', bidi['wire_json'].lower())
        # An amount label the wire cuts short of naming an amount: the menu
        # would not count that row, so nothing binds, the row is not shown and
        # every other row keeps its index.
        cut = u['cut']
        self.assertTrue(cut['candidate'])
        self.assertFalse(cut['complete'])
        self.assertEqual((0, 0), (cut['bound'], cut['kinds']))
        self.assertEqual([i for i in baseline_rows if i != 17], cut['indices'])
        self.assertTrue(cut['keep_index'])
        self.assertEqual([], cut['lookalikes'])
        for case in (bidi, cut):
            wire = json.loads(case['wire_json'])
            self.assertNotIn('Amount PIN', case['wire_json'], 'secure fields are not items')
            self.assertNotIn('127.0.0.1', case['wire_json'], 'the page address is bound, not sent')
            for ident in ('name', 'words', 'fullwidth'):
                self.assertEqual('', next(i for i in wire['items'] if i['identifier'] == ident)['value'], ident)
        self.assertEqual(0, sum(1 for i in json.loads(cut['wire_json'])['items'] if i['binding']))

    def test_submit_only_on_the_front_safari_fixture_page(self):
        c = self.r['snapshot']['submit_cases']
        self.assertEqual(['0:amount:B:5000', '1:submit:B:'], c['ok'])
        amount_only = ['0:amount:B:5000', '1:-::']
        for key in ('chrome', 'page_query', 'page_fragment', 'page_https', 'page_localhost',
                    'page_port', 'page_external', 'pages_differ', 'areas_differ', 'button_iframe', 'native', 'native_other_app'):
            self.assertEqual(amount_only, c[key], key)
        # Any live input needs the pinned app in front with its pinned window.
        for key in ('background', 'no_front', 'window_behind', 'off_screen', 'iframe', 'amount_no_page',
                    'page_userinfo', 'native_claims_page'):
            self.assertEqual(['0:-::', '1:-::'], c[key], key)
        # A pair whose path could not be read is not judged at all: the
        # snapshot is partial, nothing binds and neither is shown to be located.
        self.assertEqual([], c['ancestry_unknown'])
        self.assertEqual(['partial'], c['ancestry_unknown_snapshot'])

    def test_wire_carries_only_contract_keys_and_no_hidden_values(self):
        s = self.r['snapshot']
        self.assertEqual(['complete', 'epoch', 'items', 'pid', 'window_frame', 'window_id'], s['wire_keys'])
        self.assertEqual(['binding', 'enabled', 'focused', 'frame', 'identifier', 'index', 'label', 'role', 'value'],
                         s['item_keys'])
        self.assertEqual([[100, 100, 800, 600], [42, 7]], s['wire_window'])
        wire = json.loads(s['wire_json'])
        self.assertNotIn('Amount PIN', s['wire_json'], 'secure fields are not items')
        self.assertNotIn('127.0.0.1', s['wire_json'], 'the page address is bound, not sent')
        name = next(i for i in wire['items'] if i['identifier'] == 'name')
        self.assertEqual('', name['value'], 'a non-amount field value is not exposed')
        for ident in ('words', 'fullwidth'):
            self.assertEqual('', next(i for i in wire['items'] if i['identifier'] == ident)['value'])
        self.assertEqual(64, len(wire['items'][0]['binding']))

    def test_binding_is_stable_and_moves_with_what_it_binds(self):
        s = self.r['snapshot']
        for key in ('same_ui_same_binding', 'epoch_changes_binding', 'value_changes_amount_and_submit',
                    'frame_changes_submit', 'label_changes_binding', 'process_start_changes_binding',
                    'page_changes_amount_binding', 'web_area_changes_binding',
                    'fresh_amount_matches', 'fresh_submit_matches', 'fresh_submit_disabled',
                    'fresh_amount_secure', 'fresh_submit_left_front', 'fresh_submit_navigated', 'index_changes_binding',
                    'fresh_amount_left_front', 'fresh_amount_window_behind', 'fresh_amount_ancestry_unknown'):
            self.assertTrue(s[key], key)
        self.assertEqual(['1:amount:B:', '2:-::'], s['empty_amount_no_submit'],
                         'submit binds only a paired non-empty amount')

    def test_incomplete_oversized_or_ambiguous_snapshots_bind_nothing(self):
        s = self.r['snapshot']
        self.assertEqual(['partial'], s['incomplete'])
        self.assertEqual(['partial', '200', '0'], s['oversize'])
        self.assertFalse(s['too_many_candidates'])
        self.assertFalse(s['candidate_without_frame'])
        self.assertFalse(s['candidate_unknown_ancestry'])
        self.assertTrue(s['non_candidate_unknown_ancestry'])
        self.assertEqual(['partial', 'no_wire'], s['bad_window'])
        self.assertEqual(['error', 'live_window_frame_unavailable', 'not_started'], s['bad_window_reply'])
        self.assertEqual(['partial', 'no_wire'], s['huge_window'])

    def test_no_input_into_a_live_builds_own_menu_app(self):
        o = self.r['own_ui']
        refused = 'error/haejo_ui_input_refused/not_started/3'
        for key in ('live_click', 'live_set_value', 'live_menu', 'unknown_click', 'unreadable_process',
                    'alias_case', 'alias_name'):
            self.assertEqual(refused, o[key], key)
        for key in ('live_read', 'ordinary_click', 'name_other_app', 'dev_preview', 'other_app'):
            self.assertEqual('go', o[key], key)
        self.assertEqual(0, o['other_app_lookups'], 'no lookup for other apps')
        self.assertEqual(0, o['read_lookups'])
        self.assertEqual([777, 777], o['asked_pids'], 'the validated pid only')
        self.assertEqual(['unknown', 'ordinary', 'live', 'unknown', 'unknown', 'ordinary'], o['build'])

    def test_offscreen_candidates_make_the_snapshot_partial_without_renumbering(self):
        o = self.r['snapshot']['offscreen_candidates']
        hidden = 19
        baseline_rows = [1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18]
        # Visible baseline rows named "금액" (amount) or "제출" (submit), and the rest.
        amount_named, submit_named = [1, 7, 8, 9, 14, 15, 17, 18], [2, 10]
        amount_unrelated = [i for i in baseline_rows if i not in amount_named]
        submit_unrelated = [i for i in baseline_rows if i not in submit_named]
        self.assertEqual([2, 4, 5, 6, 10, 11, 16], amount_unrelated)
        self.assertEqual([1, 4, 5, 6, 7, 8, 9, 11, 14, 15, 16, 17, 18], submit_unrelated)
        # Not visible, inside the window or not (or with no frame at all): it
        # and its visible look-alikes are not shown, so a spoken name never
        # finds a look-alike in its place. Unrelated rows stay, locate-only.
        for name, shown, lookalikes in (
                ('partly_outside', amount_unrelated, []), ('wholly_outside', amount_unrelated, []),
                ('disabled_outside', amount_unrelated, []), ('zero_size', amount_unrelated, []),
                ('no_frame', amount_unrelated, []), ('above', amount_unrelated, []),
                ('thin_inside', amount_unrelated, []), ('thin_disabled_inside', amount_unrelated, []),
                ('submit_outside', submit_unrelated, []), ('submit_partly_outside', submit_unrelated, []),
                ('submit_no_frame', submit_unrelated, []), ('submit_thin_inside', submit_unrelated, [])):
            case = o[name]
            self.assertFalse(case['complete'], name)
            self.assertEqual((0, 0), (case['bound'], case['kinds']), name)
            wire = json.loads(case['wire_json'])
            self.assertFalse(wire['complete'], name)
            self.assertEqual([], [i['index'] for i in wire['items'] if i['binding'] or i['value']], name)
            # visible unrelated names stay, under the indices they were read at
            self.assertEqual(shown, case['indices'], name)
            self.assertTrue(case['keep_index'], name)
            self.assertNotIn(hidden, case['indices'], name)
            self.assertEqual(lookalikes, case['lookalikes'], name)
        edge = o['edge_inside']
        self.assertTrue(edge['complete'])
        self.assertIn(hidden, edge['indices'])
        self.assertTrue(edge['keep_index'])

    def test_live_observe_reply_is_minimal(self):
        s = self.r['snapshot']
        self.assertEqual(['live', 'obs_id', 'target', 'type'], s['reply_keys'])
        self.assertEqual(['observation', 's1', 'com.apple.Safari'], s['reply_obs'])

    def test_wire_values_meet_the_shared_limits(self):
        self.assertEqual([[10, -21, 4, 4], [], [0, 0, 100000, 1], [], [-1000000, 1000000, 1, 1], [], []],
                         self.r['wire_rect'])
        self.assertEqual([True, True, True, False, False, False, False, False, False, False], self.r['static_code'])
        heavy, hangul = self.r['display_bytes']
        self.assertLessEqual(heavy, 512)
        self.assertGreater(heavy, 0)
        self.assertEqual(360, hangul)
        self.assertFalse(self.r['heavy_label_stable'])

    def test_pointer_is_locate_only(self):
        s = self.r['snapshot']
        self.assertEqual([True, False, False, False], s['pointer_accept'])
        self.assertFalse(s['pointer_bad_window'])
        self.assertEqual([150.5, 160.25], s['pointer_wire'])
        self.assertTrue(s['pointer_outside_absent'])
        self.assertTrue(s['pointer_not_bound'])
        self.assertTrue(s['pointer_over_false'])

    # ---- the recheck
    def test_guard_order_and_penultimate_loss(self):
        g = self.r['guard']
        self.assertEqual('ok', g['ok'])
        self.assertEqual('aborted_by_user', g['stopped'])
        self.assertEqual(0, g['stopped_reads_nothing'])
        self.assertEqual('client_disconnected', g['disconnected'])
        self.assertEqual('live_session_expired', g['expired'])
        self.assertEqual('live_epoch_stale', g['epoch_invalidated'])
        self.assertEqual('live_epoch_stale', g['epoch_other'])
        self.assertEqual('live_observation_stale', g['obs_stale'])
        self.assertEqual('window_scope_changed', g['scope_changed'])
        self.assertEqual('live_foreground_changed', g['foreground_changed'])
        self.assertEqual('live_target_changed', g['value_changed'])
        self.assertEqual('live_target_changed', g['unreadable'])
        self.assertEqual('aborted_by_user', g['stop_during_read'])
        self.assertEqual('client_disconnected', g['gone_during_read'])
        self.assertEqual('ok', g['connection_live'])
        self.assertEqual('live_epoch_stale', g['closed_during_read'])
        self.assertEqual('live_epoch_stale', g['connection_closed'])
        self.assertEqual('live_foreground_changed', g['front_lost_during_read'], 'front read again at the end')
        self.assertEqual('window_scope_changed', g['scope_lost_during_read'])
        self.assertEqual('live_foreground_changed', g['foreground_default'])
        # a read the stop or the caller's exit cut short reports that, not a changed target
        self.assertEqual('aborted_by_user', g['stop_cuts_read'])
        self.assertEqual('client_disconnected', g['gone_cuts_read'])
        self.assertEqual('aborted_by_user', g['stop_during_changed_read'])

    # ---- carrying the request, and the page
    def test_live_context_is_typed_in_flight_and_unforgeable(self):
        c = self.r['context']
        self.assertEqual('ordinary', c['plain_idle'])
        self.assertEqual('refused:live_context_lost', c['plain_while_live'], 'a lost marker is never served as ordinary')
        self.assertEqual('refused:live_context_lost', c['ping_while_live'])
        self.assertEqual('live', c['marked_observe'])
        self.assertEqual('live', c['marked_act'])
        for key in ('marked_capture', 'foreign_marker', 'marker_not_in_flight', 'json_marker', 'string_marker'):
            self.assertEqual('refused:live_context_invalid', c[key], key)
        self.assertEqual('refused("live_field_invalid")', c['admit_forged'])
        self.assertEqual('refused("live_field_invalid")', c['admit_forged_live'])
        self.assertEqual([True, True, True], c['in_flight'])

    def test_web_ancestry_is_read_whole_and_never_guessed(self):
        a = self.r['context']['ancestry']
        self.assertEqual('native', a['native'])
        self.assertEqual('web:2:top', a['web'])
        self.assertEqual('web:1:nested', a['nested'])
        for key in ('role_unreadable', 'parent_failed', 'parent_failed_in_web', 'no_window', 'other_window_role',
                    'not_app_root', 'top_too_early', 'no_end', 'area_above_window', 'steps_after_end', 'empty'):
            self.assertEqual('unknown', a[key], key)

    def test_bounded_path_read_binds_valid_paths_as_before(self):
        rd = self.r['context']['read']
        web = rd['web']
        self.assertEqual(['step10', 'step11', 'step12', 'step13', 'step14', 'step1', 'step0', 'page', 'frame'], web['reads'])
        self.assertEqual([False, True, True, 1012, 'http://127.0.0.1:8765/expense', 'known:100,180,800,520', True, True],
                         [web[k] for k in ('unknown', 'web', 'top', 'area', 'page', 'viewport', 'bound', 'complete')])
        native = rd['native']
        self.assertEqual(['step10', 'step11', 'step1', 'step0'], native['reads'], 'no page or frame read for native')
        self.assertEqual([False, False, 'none', True, True],
                         [native[k] for k in ('unknown', 'web', 'viewport', 'bound', 'complete')])
        # Without any scroll area on the path: the window rule, as before.
        key = 'web_no_scroll_area'
        self.assertEqual(['none', True, True, False], [rd[key][k] for k in ('viewport', 'bound', 'complete', 'unknown')], key)
        self.assertNotIn('frame', rd[key]['reads'], key)
        # A scroll area with a group between it and the web area clips too.
        key = 'scroll_area_not_direct'
        self.assertEqual(['known:100,180,800,520', True, True, False, [13]],
                         [rd[key][k] for k in ('viewport', 'bound', 'complete', 'unknown', 'frame_nodes')], key)
        self.assertEqual(['none', False, True, []],
                         [rd['nested_with_scroll'][k] for k in ('viewport', 'bound', 'complete', 'frame_nodes')],
                         'a nested frame is refused without reading any frame')
        for key, value in rd.items():
            if isinstance(value, dict):
                self.assertLessEqual(value['max_budget'], 0.25, key)

    def test_bounded_path_read_is_unknown_when_slow_failed_cyclic_or_stopped(self):
        rd = self.r['context']['read']
        for key in ('slow', 'late_step', 'failed', 'cyclic', 'window_self_parent', 'deep', 'stopped',
                    'past_deadline', 'nan_clock', 'page_late', 'no_time_for_page', 'stopped_before_page'):
            self.assertTrue(rd[key]['unknown'], key)
            self.assertFalse(rd[key]['bound'], key)
            self.assertFalse(rd[key]['complete'], key + ': partial, so rows are not renumbered')
        # Slow: each read gets at most what is left, and none starts after the deadline.
        self.assertEqual(['step10', 'step11', 'step12', 'step13'], rd['slow']['reads'])
        self.assertAlmostEqual(0.1, rd['slow']['last_budget'], places=5)
        self.assertAlmostEqual(0.05, rd['late_step']['last_budget'], places=5)
        self.assertEqual('step1', rd['late_step']['reads'][-1], 'a read that ends late ends the walk')
        # A cycle ends at the first repeat, not at the depth limit.
        self.assertEqual(5, len(rd['cyclic']['reads']))
        self.assertEqual(6, len(rd['window_self_parent']['reads']))
        self.assertEqual(64, len(rd['deep']['reads']))
        self.assertEqual(['step10', 'step11'], rd['stopped']['reads'], 'a stop ends the walk at once')
        for key in ('past_deadline', 'nan_clock'):
            self.assertEqual([], rd[key]['reads'], key)
        self.assertNotIn('page', rd['no_time_for_page']['reads'], 'no read starts without budget')
        self.assertNotIn('page', rd['stopped_before_page']['reads'])
        self.assertNotIn('frame', rd['page_late']['reads'])
        self.assertEqual([0.25, 0.1, -1, -1, -1, -1], [round(x, 5) for x in rd['budget']])

    def test_an_unreadable_direct_scroll_area_allows_no_web_target(self):
        rd = self.r['context']['read']
        for key in ('frame_unreadable', 'frame_late', 'frame_empty', 'no_time_for_frame'):
            self.assertEqual(['unknown', True, False, False],
                             [rd[key][k] for k in ('viewport', 'web', 'bound', 'complete')], key)
        self.assertNotIn('frame', rd['no_time_for_frame']['reads'])
        vp = self.r['context']['viewport']
        # The amount field with no known visible area is left out of the
        # excerpt; the submit button on screen stays listed, unbound.
        self.assertEqual(['partial', '1:-::'], vp['read_unreadable'])
        self.assertEqual(['complete', '0:amount:B:5000', '1:submit:B:'], vp['read_web'])

    def test_known_viewport_rejects_clipped_targets_only(self):
        vp = self.r['context']['viewport']
        bound = ['complete', '0:amount:B:5000', '1:submit:B:']
        self.assertEqual(bound, vp['none_ok'], 'no scroll area: the window rule as before')
        self.assertEqual(bound, vp['inside'])
        self.assertEqual(['complete', '0:amount:B:5000'], vp['edge_inside'])
        # A clipped candidate is left out of the excerpt and the snapshot
        # binds nothing; the other, visible one stays listed, unbound.
        for key in ('under_toolbar', 'straddling', 'below_viewport_in_window', 'mismatched', 'invalid'):
            self.assertEqual(['partial', '1:-::'], vp[key], key)
        for key in ('unknown_button_only', 'submit_clipped'):
            self.assertEqual(['partial', '0:-::'], vp[key], key)
        self.assertEqual(['partial'], vp['unknown'], 'both hidden: nothing listed')
        self.assertEqual(['complete', '0:amount:B:5000'], vp['native'])
        self.assertEqual(['complete', '0:-::'], vp['native_with_viewport'], 'a native element has no page viewport')
        self.assertEqual(bound, vp['non_candidate_clipped'],
                         'a clipped ordinary control is no item, and costs the rows nothing')
        self.assertEqual(['complete', '0:amount:B:5000'], vp['decomposed_label'])
        self.assertEqual(['complete', '0:-::'], vp['spaced_label'])

    def test_every_scroll_area_on_the_path_clips_web_targets(self):
        rd = self.r['context']['read']
        nested = rd['nested_inside']
        self.assertEqual(['step10', 'step15', 'step11', 'step12', 'step13', 'step14', 'step1', 'step0',
                          'page', 'frame', 'frame'], nested['reads'], 'only frames of nodes already on the path')
        self.assertEqual([15, 13], nested['frame_nodes'])
        self.assertEqual(['known:150,190,500,300', True, False, True, True],
                         [nested[k] for k in ('viewport', 'web', 'native_viewport', 'bound', 'complete')])
        self.assertEqual(['known:100,180,800,520', True], [rd['nested_outer_tighter'][k] for k in ('viewport', 'bound')],
                         'the intersection, not the inner frame alone')
        self.assertEqual(['known:250,190,500,300', False, False],
                         [rd['nested_clips_field'][k] for k in ('viewport', 'bound', 'complete')])
        self.assertEqual(['known:200,200,120,24', True, True],
                         [rd['exact_visible'][k] for k in ('viewport', 'bound', 'complete')])

    def test_a_disjoint_unreadable_late_or_stopped_scroll_area_refuses(self):
        rd = self.r['context']['read']
        cases = {'nested_disjoint': [15, 13], 'nested_touching': [15, 13], 'nested_inner_unreadable': [15],
                 'nested_inner_invalid': [15], 'nested_outer_unreadable': [15, 13], 'nested_outer_late': [15, 13],
                 'nested_no_time_for_outer': [15], 'nested_stopped_between': [15], 'nested_stopped_after_last': [15, 13],
                 'native_nested_disjoint': [16, 13], 'native_scroll_unreadable': [16], 'native_scroll_late': [16],
                 'native_scroll_stopped': [16]}
        for key, nodes in cases.items():
            self.assertEqual(['unknown', False, False, False],
                             [rd[key][k] for k in ('viewport', 'bound', 'complete', 'unknown')], key)
            self.assertEqual(nodes, rd[key]['frame_nodes'], key + ': the reads end at the first refusal')
        self.assertLessEqual(rd['nested_outer_late']['elapsed'], 3.5)

    def test_each_scroll_frame_read_gets_only_the_time_left(self):
        rd = self.r['context']['read']
        b = rd['nested_budgets']
        self.assertEqual(['known:150,190,500,300', True], [b[k] for k in ('viewport', 'bound')])
        self.assertAlmostEqual(0.07, b['last_budget'], places=5)
        self.assertEqual(['page', 'frame'], rd['nested_no_time_for_outer']['reads'][-2:],
                         'no read starts without budget')
        for key, value in rd.items():
            if isinstance(value, dict):
                self.assertLessEqual(value['max_budget'], 0.25, key)

    def test_native_scroll_areas_clip_native_targets_without_page_reads(self):
        rd = self.r['context']['read']
        n = rd['native_scroll']
        self.assertEqual(['step10', 'step16', 'step11', 'step1', 'step0', 'frame'], n['reads'], 'no page read for native')
        self.assertEqual(['known:150,190,500,300', False, True, '', 0, True, True],
                         [n[k] for k in ('viewport', 'web', 'native_viewport', 'page', 'area', 'bound', 'complete')])
        self.assertEqual(['known:250,190,500,300', False, False],
                         [rd['native_scroll_clips'][k] for k in ('viewport', 'bound', 'complete')])
        self.assertEqual(['known:150,190,500,300', [16, 13], True],
                         [rd['native_nested_inside'][k] for k in ('viewport', 'frame_nodes', 'bound')])
        # Native without a scroll area, or with one only above the pinned window: as before.
        for key in ('native', 'scroll_above_window'):
            self.assertEqual(['none', False, [], True, True],
                             [rd[key][k] for k in ('viewport', 'native_viewport', 'frame_nodes', 'bound', 'complete')], key)

    def test_clips_bind_no_extra_item_and_never_mix_native_and_web(self):
        vp = self.r['context']['viewport']
        self.assertEqual(['complete', '0:amount:B:5000', '1:submit:B:'], vp['read_nested_inside'])
        self.assertEqual(['complete', '0:amount:B:5000'], vp['read_native_scroll'])
        # Clipped would-be targets make the snapshot partial and are left out
        # of it (both, as read: the submit button is outside the shifted clip too).
        for key in ('read_nested_clipped', 'read_nested_disjoint', 'read_native_clipped'):
            self.assertEqual(['partial'], vp[key], key)
        for key in ('native_clip_as_web', 'web_clip_as_native', 'native_mark_without_viewport'):
            self.assertEqual(['complete', '0:-::'], vp[key], key)
        self.assertEqual(['complete', '0:-::'], vp['native_with_viewport'], 'an unmarked native viewport stays refused')

    # ---- the one dispatch
    def test_set_amount_writes_once_after_recheck_and_reports_readback(self):
        d = self.r['dispatch']
        ok = d['set_ok']
        self.assertEqual('acted', ok['type'])
        self.assertEqual({'epoch': EPOCH, 'outcome': 'verified', 'kind': 'set_amount'}, ok['live'])
        self.assertFalse(ok['unverified'])
        self.assertEqual(['recheck', 'write', 'read'], ok['events'])
        unverified = d['set_unverified']
        self.assertEqual('dispatched', unverified['live']['outcome'])
        self.assertTrue(unverified['unverified'])
        self.assertEqual(1, unverified['writes'])

    def test_stop_or_takeover_before_input_sends_nothing(self):
        d = self.r['dispatch']
        for key, code in (('set_stopped', 'aborted_by_user'), ('press_stopped', 'aborted_by_user'),
                          ('web_stopped_before_focus', 'aborted_by_user'), ('web_stopped_after_focus', 'aborted_by_user'),
                          ('web_focus_taken_before_write', 'live_focus_changed'),
                          ('web_activated_before_write', 'live_focus_activated')):
            self.assertEqual('error', d[key]['type'], key)
            self.assertEqual(code, d[key]['error'], key)
            self.assertEqual('not_started', d[key]['effect'], key)
            self.assertEqual(0, d[key]['writes'] + d[key]['presses'], key)
        self.assertNotIn('focus', d['web_stopped_before_focus']['events'], 'checked directly before the quiet focus')

    def test_uncertain_failures_are_unknown_and_never_retried(self):
        d = self.r['dispatch']
        for key, field in (('set_timeout', 'writes'), ('set_failure', 'writes'), ('press_timeout', 'presses')):
            self.assertEqual('unknown', d[key]['effect'], key)
            self.assertEqual('unknown', d[key]['live']['outcome'], key)
            self.assertEqual(1, d[key][field], key)
        for key in ('set_unsupported', 'press_unsupported'):
            self.assertEqual('not_started', d[key]['effect'], key)

    def test_press_is_one_axpress_never_reported_as_received(self):
        ok = self.r['dispatch']['press_ok']
        self.assertEqual('acted', ok['type'])
        self.assertEqual('dispatched', ok['live']['outcome'])
        self.assertEqual('submit', ok['live']['kind'])
        self.assertTrue(ok['unverified'])
        self.assertEqual(['recheck', 'press'], ok['events'])

    def test_page_fields_focus_quietly_then_verify_exact_focus(self):
        d = self.r['dispatch']
        ok = d['web_focus_ok']
        self.assertEqual('verified', ok['live']['outcome'])
        self.assertEqual(['recheck', 'focus', 'exact', 'recheck', 'exact', 'write', 'read'], ok['events'])
        self.assertNotIn('focus', d['web_already_focused']['events'])
        for key, code in (('web_focus_unavailable', 'live_focus_unavailable'), ('web_focus_activated', 'live_focus_activated'),
                          ('web_focus_elsewhere', 'live_focus_changed'), ('web_focused_elsewhere', 'live_focus_changed')):
            self.assertEqual(code, d[key]['error'], key)
            self.assertEqual('not_started', d[key]['effect'], key)
            self.assertEqual(0, d[key]['writes'], key)


def _code(path):
    return '\n'.join(line for line in path.read_text().splitlines()
                     if not line.lstrip().startswith(('//', '///')))


def _glue(source):
    return source[source.index('func liveWindowFrame('):source.index('struct DocumentSelectionProblem')]


class LiveHelperWiring(unittest.TestCase):
    def test_live_source_has_no_other_input_route_or_logging(self):
        code = _code(HELPER / 'LiveDirective.swift')
        for banned in ('.post(', 'postToPid', 'activate(', 'kAXFocusedAttribute', 'AXRaise', 'CGWarp',
                       'NSPasteboard', 'print(', 'note(', 'Logger', 'NSLog', 'FileHandle', 'kAXSelectedTextAttribute',
                       'CGWindowListCreateImage', 'SCStream', 'SCScreenshot'):
            self.assertNotIn(banned, code, banned)
        # The pointer is read once, as a location; no event is built to post.
        self.assertEqual(['CGEvent(source: nil)?.location'], re.findall(r'CGEvent\([^)]*\)[?!]?\.?\w*', code))
        dispatch = code[code.index('enum HaejoLiveDispatch'):code.index('enum HaejoLivePointer')]
        self.assertEqual(1, dispatch.count('io.write('))
        self.assertEqual(1, dispatch.count('io.press('))
        self.assertNotIn('while', dispatch, 'no retry loop around the input')
        self.assertNotIn('"verified"', dispatch[dispatch.index('case .press:'):], 'a press is never verified')
        reader = code[code.index('enum HaejoLiveReader'):]
        listed = reader[reader.index('static let attributes'):reader.index('static func facts')]
        self.assertNotIn('AXValue"', listed, 'content is not read from every element')
        self.assertEqual(1, reader.count('kAXValueAttribute as CFString, &value'))
        self.assertIn('guard detail, facts.candidate', reader)
        # The short timeout is restored on every element it was set on, and
        # is never longer than messagingTimeout nor the app default (0).
        sets = re.findall(r'AXUIElementSetMessagingTimeout\(element, (\w+)\)', reader)
        self.assertEqual(['timeout', '0'], sets)
        bounded = reader[reader.index('static func bounded'):reader.index('typealias Up')]
        self.assertIn('defer { _ = AXUIElementSetMessagingTimeout(element, 0) }', bounded)
        self.assertIn('timeout: Float = messagingTimeout', bounded)
        self.assertIn('let timeout = timeout.isFinite ? min(max(timeout, minimumTimeout), messagingTimeout) : minimumTimeout',
                      bounded)
        self.assertIn('bounded(element, timeout: timeout) { unboundedFacts(element', reader)
        # Every path read takes the budget it is given.
        for name in ('static func roleAndParent', 'static func frame', 'static func page'):
            body = reader[reader.index(name):]
            self.assertIn('bounded(element, timeout: timeout) {', body[:body.index('\n    }\n')], name)
        self.assertEqual(1, reader.count('AXUIElementCopyAttributeValue(element, "AXURL"'))
        for banned in ('AXUIElementSetAttributeValue', 'AXUIElementPerformAction'):
            self.assertNotIn(banned, reader, 'the reader only reads')

    def test_own_live_panel_refusal_sits_before_any_input_on_the_validated_pid(self):
        source = _code(HELPER / 'HaejoHelper.swift')
        body = source[source.index('func act(_ obsID: String'):source.index('    switch name {\n    case "window_input":')]
        own = body.index('HaejoLiveOwnUI.refusal(name: action["name"] as? String ?? "", target: target, pid: p,')
        self.assertLess(body.index('guard let p = pid(forBundle: target)'), own)
        self.assertLess(body.index('guard p == latestTargetPID'), own)
        for later in ('validateDocumentObservation(target)', 'ensureVisibleControl(', 'func element()',
                      'mismatch(want', 'NativeApproval.gate(', 'if let liveDispatch'):
            self.assertLess(own, body.index(later), later)
        self.assertIn('bundleOf: haejoTargetBundle, build: haejoTargetBuild) {\n        return refusal\n    }', body)
        self.assertEqual(1, source.count('HaejoLiveOwnUI.refusal('))
        # The readers ask only about the process they are given.
        glue = _glue(source)
        bundle = glue[glue.index('func haejoTargetBundle('):glue.index('func haejoTargetBuild(')]
        build = glue[glue.index('func haejoTargetBuild('):glue.index('func liveForeground(')]
        for reader in (bundle, build):
            self.assertIn('NSRunningApplication(processIdentifier: pid)', reader)
            for banned in ('runningApplications', 'NSWorkspace', 'withBundleIdentifier', '/Applications', 'AXUIElement'):
                self.assertNotIn(banned, reader)
        self.assertIn('Contents/Info.plist', build)
        self.assertIn('return .unknown', build)

    def test_live_dispatch_sits_after_every_existing_gate_in_act(self):
        source = _code(HELPER / 'HaejoHelper.swift')
        body = source[source.index('func act(_ obsID: String'):source.index('    switch name {\n    case "window_input":')]
        order = ['guard obsID == latestObsID', 'guard p == latestTargetPID', 'abortState.isStopped',
                 'ensureVisibleControl(', 'mismatch(want', 'NativeApproval.gate(', '\n    waitedForCard()\n',
                 'if let liveDispatch']
        positions = [body.index(marker) for marker in order]
        self.assertEqual(sorted(positions), positions, 'live input only after the ordinary gates')
        self.assertEqual(1, source.count('liveDispatch(element(), p)'))

    def test_live_glue_uses_only_the_dedicated_ax_calls(self):
        glue = _glue(_code(HELPER / 'HaejoHelper.swift'))
        self.assertEqual(1, glue.count('AXUIElementSetAttributeValue(element, kAXValueAttribute'))
        self.assertEqual(1, glue.count('AXUIElementPerformAction(element, kAXPressAction'))
        self.assertEqual(1, glue.count('kAXSelectedTextRangeAttribute'), 'the only focus means is the caret')
        for banned in ('kAXFocusedAttribute as CFString', 'webSetValue', 'webTypeText', 'withWebForeground',
                       'webFocusBehind', 'submit_authorized', 'note(', 'NSLog', 'print(', '.activate(',
                       'CGWindowListCopyWindowInfo', 'captureWindow(', 'elementAtPoint('):
            self.assertNotIn(banned, glue, banned)
        self.assertNotIn('webAreaAncestor(element) != nil', glue[:glue.index('func liveObserve(')],
                         'page context comes from the whole read path, not a nil-on-failure walk')
        for needed in ('NativeApproval.callerGone()', 'abortState.isStopped', 'connection.pin(start:',
                       'requestDeadline',
                       'foreground: { liveForeground(snapshot.scope.pid, pinnedWindow)\n'
                       '            && HaejoLiveCover.clear(windowID: snapshot.scope.windowID, pid: snapshot.scope.pid, areas: coverAreas,\n'
                       '                                    list: { liveCoverRows(snapshot.scope.windowID) }, stopped: liveReadStopped) },',
                       'HaejoLiveAncestry.context(&facts, from: element, reader: HaejoLiveReader.ancestry(window: window),',
                       'now.windowFront = now.frontPID == now.pid && liveWindowFront(',
                       'liveWindowOnScreen(', 'liveWebContext(',
                       'HaejoLive.readSeconds', 'HaejoLive.maxCandidates',
                       # The pointer: what is on top (system-wide), owned by the pinned pid, in the pinned window.
                       'HaejoLivePointer.topmost(at: point, pid: scope.pid, hit: HaejoLivePointer.systemHit,',
                       'owner: HaejoLivePointer.owner)',
                       'attr(hit, kAXWindowAttribute as String)', 'return CFEqual(owner, scope.window)'):
            self.assertIn(needed, glue, needed)

    def test_every_live_path_read_runs_inside_a_deadline(self):
        glue = _glue(_code(HELPER / 'HaejoHelper.swift'))
        # No path walk of its own in the glue: the bounded one in LiveDirective.swift.
        for banned in ('roleAndParent(', 'HaejoLiveAncestry.evaluate(', 'attr(area', 'while let current'):
            self.assertNotIn(banned, glue, banned)
        context = glue[glue.index('func liveWebContext('):glue.index('func liveFreshFacts(')]
        self.assertIn('deadline: Double', context)
        self.assertIn('deadline: deadline, stopped: liveReadStopped)', context)
        observe = glue[glue.index('func liveObserve('):glue.index('func liveFocusQuietly(')]
        loop = observe[observe.index('for (index, element) in latestElements.enumerated()'):observe.index('let front = ')]
        self.assertIn('HaejoLiveAncestry.budget(now: ProcessInfo.processInfo.systemUptime, deadline: deadline)', loop)
        self.assertIn('timeout: timeout)', loop)
        self.assertIn('liveWebContext(&read, element, window: scope.window, deadline: deadline)', loop)
        fresh = glue[glue.index('func liveFreshFacts('):glue.index('func liveWindowOnScreen(')]
        self.assertIn('HaejoLiveReader.facts(element, timeout: timeout)', fresh)
        self.assertIn('guard !liveReadStopped(), ProcessInfo.processInfo.systemUptime <= deadline else { return nil }', fresh)
        act = glue[glue.index('func liveAct('):]
        binding = act[act.index('freshBinding: {'):act.index('func recheck()')]
        self.assertLess(binding.index('let deadline = ProcessInfo.processInfo.systemUptime + HaejoLive.recheckSeconds'),
                        binding.index('liveWindowFront('), 'the recheck budget covers every read in it')
        self.assertEqual(2, binding.count('window: pinnedWindow, deadline: deadline)'))
        code = _code(HELPER / 'LiveDirective.swift')
        self.assertIn('static let recheckSeconds: Double = 1', code)
        reader = code[code.index('static func ancestry(window: AXUIElement)'):]
        self.assertIn('isWindow: { CFEqual($0, window) }', reader)
        self.assertIn('same: { CFEqual($0, $1) }', reader)

    def test_no_thread_or_global_carries_the_live_request(self):
        source = _code(HELPER / 'HaejoHelper.swift')
        self.assertNotIn('haejoLiveActive', source)
        self.assertNotIn('threadDictionary', source)
        self.assertNotIn('threadDictionary', _code(HELPER / 'LiveDirective.swift'))

    def test_shared_walk_and_observe_take_only_a_defaulted_strict_flag(self):
        # Legacy tests compile sliced walk/observe bodies with fixed stubs:
        # no live symbol and no new global may appear in them.
        source = _code(HELPER / 'HaejoHelper.swift')
        walk = source[source.index('func walk(_ el: AXUIElement'):source.index('enum ObservationOmission')]
        observe = source[source.index('func observe(_ target: String, requireWindow'):source.index('func act(_ obsID: String')]
        self.assertIn('strictRead: ((ObservationNodeSnapshot?) -> Bool)? = nil,\n          selectedByParent: Bool = false) {', walk)
        # selectedByParent stays the last argument at both child walks
        self.assertEqual(2, walk.count('strictRead: strictRead, selectedByParent: selectedByParent || chosen.contains(child))')
                         + walk.count('strictRead: strictRead,\n                         selectedByParent: selectedByParent || chosen.contains(child))'))
        self.assertIn('if depth > 25 { reveal?.complete = false; if strictRead != nil { truncated = true }; return }', walk)
        self.assertIn('if let strictRead, strictRead(snapshot) { truncated = true }', walk)
        # every recursive walk passes it on
        self.assertEqual(walk.count('walk(') - 1, walk.count('strictRead: strictRead') + walk.count('strictRead:strictRead'))
        # ... and the injected stop, right before it
        self.assertIn('stopped: (() -> Bool)? = nil,\n          strictRead:', walk)
        self.assertEqual(walk.count('walk(') - 1, walk.count('stopped: stopped, strictRead: strictRead')
                         + walk.count('stopped:stopped,strictRead:strictRead'))
        # Asked before every node and before every further child or window control read.
        first = walk.index('if let stopped, stopped() { truncated = true; reveal?.complete = false; return }')
        self.assertLess(first, walk.index('if depth > 25'))
        self.assertLess(first, walk.index('ObservationNodeSnapshot(el)'))
        self.assertEqual(4, walk.count('if let stopped, stopped() { truncated = true'))
        self.assertIn('strictTraversal: Bool = false) -> [String: Any] {', observe)
        self.assertIn('let strictRead: ((ObservationNodeSnapshot?) -> Bool)? = strictTraversal ? observationStrictReadFailed : nil',
                      observe)
        self.assertEqual(2, observe.count('strictRead: strictRead)'), 'first walk and the leftover-budget resume')
        self.assertEqual(2, observe.count('stopped: stopped, strictRead: strictRead)'))
        # Live only, latched per observation, and from the shared stop/caller check.
        self.assertIn('let stopped: (() -> Bool)? = strictTraversal ? {\n'
                      '        if !stopLatched { stopLatched = liveReadStopped() }\n'
                      '        return stopLatched\n    } : nil', observe)
        self.assertEqual(1, observe.count('liveReadStopped()'))
        self.assertIn('if let stopped, stopped() { truncated = true }\n    let obsID =', observe)
        self.assertIn('if !block.isEmpty, stopped?() != true,', observe)
        # Ordinary continuation never stops mid-walk on its own.
        cont = source[source.index('func observeContinuation('):source.index('func observe(_ target: String, requireWindow')]
        self.assertNotIn('stopped', cont)
        for body in (walk, observe):
            for symbol in ('HaejoLive', 'liveObserve', 'liveAct', 'observationDepthLimited'):
                self.assertNotIn(symbol, body)
        # Only the live observation asks for it.
        self.assertEqual(1, source.count('strictTraversal: true'))
        self.assertIn('observe(target, requireWindow: true, strictTraversal: true)', _glue(source))

    def test_live_observe_never_returns_the_ordinary_observation(self):
        glue = _glue(_code(HELPER / 'HaejoHelper.swift'))
        body = glue[glue.index('func liveObserve('):glue.index('func liveFocusQuietly(')]
        self.assertNotIn('return reply', body)
        self.assertIn('HaejoLive.staticCode(reply["error"]) ?? "live_observe_failed"', body)
        self.assertIn('return HaejoLive.refusal("live_observation_mismatch")', body)
        self.assertTrue(body.rstrip().endswith('return snapshot.reply(target: target)\n}'))
        for line in re.findall(r'return ([^\n]+)', body):
            self.assertTrue(line.startswith(('HaejoLive.refusal(', 'snapshot.reply(', 'false', 'CFEqual(')), line)
        # The budget is checked again after the last read (pointer included).
        last = body.index('HaejoLivePointer.sample(')
        self.assertIn('ProcessInfo.processInfo.systemUptime > deadline',
                      body[last:body.index('HaejoLiveSnapshotBuilder.build(')])
        self.assertNotIn('windowIdentity: msg', body, 'no window metadata in a live reply')

    def test_directive_lifetime_matches_the_shared_budget(self):
        code = _code(HELPER / 'LiveDirective.swift')
        self.assertIn('static let directiveSeconds: Double = 170', code)
        self.assertIn('lifetime: Double = HaejoLive.directiveSeconds', code)

    def test_serve_attaches_the_typed_context_only_after_admission(self):
        source = _code(HELPER / 'HaejoHelper.swift')
        serve = source[source.index('@Sendable func serve(connection fd: Int32)'):source.index('@Sendable func runtimeOutcome')]
        self.assertIn('let live = HaejoLiveConnection()', serve)
        self.assertIn('switch live.admit(&msg)', serve)
        live_case = serve[serve.index('case .live(let request):'):serve.index('case .ordinary:')]
        self.assertIn('msg[HaejoLiveContext.key] = context', live_case)
        self.assertIn('HaejoLiveInFlight.shared.serving(context) { session.respond(msg,connection:fd) }', live_case)
        self.assertEqual(1, source.count('HaejoLiveContext.key] ='), 'attached in one place only')
        self.assertIn('live.invalidate()', serve)
        handle = source[source.index('func handle(_ msg: [String: Any]) -> [String: Any] {'):source.index('func liveWindowFrame(')]
        first = handle[:handle.index('let inputLease')]
        self.assertIn('HaejoLiveContext.route(msg, inFlight: HaejoLiveInFlight.shared.current)', first,
                      'routed before any lease, indicator or dispatch')
        self.assertIn('if case .refused(let code) = liveRoute { return HaejoLive.refusal(code) }', first)
        self.assertIn('if let context = liveContext { return liveObserve(', handle)
        self.assertIn('if let context = liveContext { return liveAct(', handle)

    def test_parallel_session_passes_the_same_message_to_handle(self):
        """The marker rides in the message; every route into handle passes it."""
        code = _code(HELPER / 'ParallelWindows.swift')
        calls = re.findall(r'\bhandle\(([^)]*)\)', code)
        self.assertTrue(calls)
        self.assertEqual({'msg'}, set(calls))

    def test_capability_is_advertised_and_declared_helper_only(self):
        source = (HELPER / 'HaejoHelper.swift').read_text()
        caps = source[source.index('let helperCapabilities: [String] = ['):source.index('] + experimentalForegroundCapabilities')]
        self.assertIn('"live.v1"', caps)
        contract = (ROOT / 'tests/test_helper_contract.py').read_text()
        only = contract[contract.index('SIGNED_HELPER_ONLY = frozenset({'):]
        self.assertIn('"live.v1"', only[:only.index('})')])

    def test_build_lists_the_live_source(self):
        self.assertIn('"LiveDirective.swift"', (HELPER / 'build.sh').read_text())

    @unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
    def test_whole_helper_typechecks_from_the_build_source_list(self):
        """Type-check only: nothing is linked, signed or run."""
        build = (HELPER / 'build.sh').read_text()
        args = shlex.split(re.search(r'SWIFT_ARGS=\((.*?)\)\n', build, re.S).group(1))
        sources = [a for a in args if a.endswith('.swift')]
        with tempfile.TemporaryDirectory(prefix='haejo-live-typecheck-') as folder:
            folder = Path(folder)
            paths = []
            for source in sources:
                name = source.replace('$STAGE/', '')
                if source.startswith('$STAGE/'):
                    original = 'HaejoHelper.swift' if name == 'main.swift' else name
                    shutil.copy(HELPER / original, folder / name)
                    paths.append(str(folder / name))
                else:
                    paths.append(str((HELPER / source).resolve()))
            checked = subprocess.run([swiftc(), '-typecheck', '-target', TARGET, *sdk_args(), *paths],
                                     capture_output=True, text=True, timeout=600)
        self.assertEqual(0, checked.returncode, checked.stderr[-4000:])


WALK_STUBS = r'''
import Foundation
typealias AXUIElement = Int
let kAXRoleAttribute = "AXRole", kAXWindowRole = "AXWindow", kAXEnabledAttribute = "AXEnabled"
let kAXSelectedAttribute = "AXSelected", kAXChildrenAttribute = "AXChildren"
let maxTreeNodes = 2500, maxChildrenPerNode = 60
let interactableRoles: Set<String> = ["AXWindow", "AXButton"]
var graph: [Int: [Int]] = [:]
var failing: Set<Int> = []
struct ObservationNodeSnapshot {
 let node: Int
 init?(_ node: Int) { self.node = node }
 func string(_ name: String) -> String? { name == "AXRole" ? (node == 0 ? "AXWindow" : "AXButton") : nil }
 func value(_ name: String) -> Any? { name == "AXChildren" ? graph[node] ?? [] : nil }
 func label(role: String, quoteValues: Bool) -> String { "Title: n" + String(node) }
}
final class ObservationReadMetrics {
 var packetAttempts=0,packetFallbacks=0,secondaryActionReads=0
 var packetNanos:UInt64=0,secondaryActionNanos:UInt64=0
}
final class ObservationRevealScan { var complete=true; var revealed=0; var available:Bool { false }; func matches(_ n:Int)->Bool { false } }
func str(_ el: Int, _ key: String) -> String? { nil }
func attr(_ el: Int, _ key: String) -> Any? { nil }
func label(_ el: Int, quoteValues: Bool) -> String { "" }
func secondaryActionsOf(_ el: Int) -> [String] { [] }
func windowControlElement(_ node:Int,_ key:String)->Int? {nil}
enum ObservationOmission { case node(Int, depth: Int); case children(parent: Int, start: Int, count: Int, firstSkipped: Int, depth: Int) }
var observationOmission: ((ObservationOmission) -> Void)? = nil
var readSecondaryActions = true
var walkSeen: Set<Int>? = nil
func documentURLSyntaxPath(_ value: String) -> String? { nil }
func quotedLabelValue(_ value: String) -> String? { nil }
'''

WALK_DRIVER = r'''
func run(_ strict: Bool) -> [Any] {
 var lines: [String] = [], elements: [Int] = [], visited = 0, truncated = false
 walkSeen = []
 walk(0, depth: 0, out: &lines, elements: &elements, visited: &visited, truncated: &truncated,
      strictRead: strict ? { snapshot in snapshot.map { failing.contains($0.node) } ?? true } : nil)
 return [elements.count, truncated]
}
var out: [String: [Any]] = [:]
graph = Dictionary(uniqueKeysWithValues: (0..<30).map { ($0, [$0 + 1]) })
out["deep_plain"] = run(false); out["deep_strict"] = run(true)
graph = [0: [1, 2], 2: [3]]
out["shallow_plain"] = run(false); out["shallow_strict"] = run(true)
failing = [3]
out["failed_plain"] = run(false); out["failed_strict"] = run(true)
print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
'''

CLASSIFIER_DRIVER = r'''
import Foundation
import ApplicationServices
struct ObservationNodeSnapshot { let values: [String: Any] }
func failure(_ error: AXError) -> Any { var e = error; return AXValueCreate(.axError, &e)! }
let app = AXUIElementCreateApplication(1)
let cases: [ObservationNodeSnapshot?] = [
 nil,
 ObservationNodeSnapshot(values: ["AXRole": "AXButton", "AXChildren": NSArray()]),
 ObservationNodeSnapshot(values: ["AXRole": "AXGroup", "AXChildren": NSArray(array: [app])]),
 ObservationNodeSnapshot(values: ["AXRole": failure(.noValue), "AXChildren": failure(.attributeUnsupported)]),
 ObservationNodeSnapshot(values: ["AXRole": "AXGroup", "AXChildren": failure(.cannotComplete)]),
 ObservationNodeSnapshot(values: ["AXRole": failure(.failure), "AXChildren": NSArray()]),
 ObservationNodeSnapshot(values: ["AXRole": "AXGroup"]),
 ObservationNodeSnapshot(values: ["AXRole": "AXGroup", "AXChildren": "x"]),
 ObservationNodeSnapshot(values: ["AXRole": NSNumber(value: 1), "AXChildren": NSArray()]),
 ObservationNodeSnapshot(values: ["AXRole": "AXButton", "AXChildren": failure(.noValue)]),
 ObservationNodeSnapshot(values: ["AXRole": "AXButton", "AXChildren": failure(.attributeUnsupported)]),
 ObservationNodeSnapshot(values: ["AXRole": "", "AXChildren": NSArray()]),
 ObservationNodeSnapshot(values: ["AXRole": failure(.attributeUnsupported), "AXChildren": NSArray()]),
 ObservationNodeSnapshot(values: ["AXChildren": NSArray()]),
 ObservationNodeSnapshot(values: ["AXRole": failure(.cannotComplete), "AXChildren": failure(.noValue)]),
]
print(String(data: try! JSONSerialization.data(withJSONObject: cases.map(observationStrictReadFailed)), encoding: .utf8)!)
'''


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveStrictTraversal(unittest.TestCase):
    """The shared walk, sliced the way the legacy tests slice it, in strict and plain mode."""

    def _run(self, script):
        with tempfile.TemporaryDirectory(prefix='haejo-live-strict-') as folder:
            path = Path(folder) / 'main.swift'
            path.write_text(script)
            built = subprocess.run([swiftc(), '-target', TARGET, *sdk_args(), str(path), '-o', str(Path(folder) / 'run')],
                                   capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            ran = subprocess.run([str(Path(folder) / 'run')], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, ran.returncode, ran.stderr[-4000:])
            return json.loads(ran.stdout)

    def test_strict_walk_truncates_at_the_depth_limit_and_on_unreadable_nodes(self):
        source = (HELPER / 'HaejoHelper.swift').read_text()
        walker = source[source.index('func walk(_ el: AXUIElement, depth: Int, out:'):source.index('enum ObservationOmission')]
        out = self._run(WALK_STUBS + walker + WALK_DRIVER)
        # Plain walks are unchanged: the depth cutoff and a failed node are silent.
        self.assertEqual([26, False], out['deep_plain'])
        self.assertEqual([4, False], out['shallow_plain'])
        self.assertEqual([4, False], out['failed_plain'])
        # Strict: the same nodes, but the tree says it is not whole.
        self.assertEqual([26, True], out['deep_strict'])
        self.assertEqual([4, False], out['shallow_strict'])
        self.assertEqual([4, True], out['failed_strict'])

    def test_read_failure_is_told_apart_from_an_ordinary_leaf(self):
        source = (HELPER / 'HaejoHelper.swift').read_text()
        start = source.index('func observationStrictReadFailed(')
        function = source[start:source.index('\n}\n', start) + 3]
        self.assertNotIn('AXUIElementCopy', function, 'judged from the batch already read')
        out = self._run(CLASSIFIER_DRIVER + function)
        self.assertEqual([
            True,   # no batch
            False,  # role + empty children
            False,  # role + children
            True,   # role "no value" (children unsupported): proves nothing
            True,   # children transport failure
            True,   # role transport failure
            True,   # children missing from the batch
            True,   # children of the wrong type
            True,   # role of the wrong type
            False,  # real role, children "no value": a leaf
            False,  # real role, children unsupported: a leaf
            True,   # empty role
            True,   # role unsupported
            True,   # role missing from the batch
            True,   # role failure even with a leaf-looking children entry
        ], out)


if __name__ == '__main__':
    unittest.main()
