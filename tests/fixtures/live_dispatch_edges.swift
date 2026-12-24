// Pure fakes over helper/LiveDirective.swift: the recheck guard, the one
// dispatch, its quiet focus and the pinned-window re-read. No AX, no screen,
// no process.
//
// Every read the dispatch makes before its caret, write or press is listed
// from a normal run (the focus wait included, turn by turn); then each of
// those reads, one at a time, turns a stop, a caller exit, an expiry or the
// act's input deadline on while it is in progress.

import Foundation
import CoreGraphics
import ApplicationServices

let E = "0123456789abcdef0123456789abcdef"
let B = String(repeating: "b", count: 64)
let mutations: Set<String> = ["CARET", "WRITE", "PRESS"]
let kinds = ["stop", "gone", "expire", "deadline"]
/// The fake page reports focus on this turn of the focus wait.
let focusTurn = 3

final class World {
    var stopped = false, gone = false, expired = false, deadlinePassed = false
    var focused = false
    var value = ""
    var clock = 0.0
    var events: [String] = []
    var counts: [String: Int] = [:]
    var inject: (read: String, nth: Int, what: String)?

    /// One fake read in progress: recorded, and the injection lands now.
    func read(_ name: String) {
        let n = (counts[name] ?? 0) + 1
        counts[name] = n
        events.append("\(name)#\(n)")
        guard let inject, inject.read == name, inject.nth == n else { return }
        switch inject.what {
        case "stop": stopped = true
        case "gone": gone = true
        case "expire": expired = true
        default: deadlinePassed = true
        }
    }
}

func guardFor(_ w: World) -> HaejoLiveGuard {
    HaejoLiveGuard(
        stopped: { w.stopped }, callerGone: { w.gone }, expired: { w.expired },
        inputDeadlinePassed: { w.deadlinePassed }, currentEpoch: { E },
        observationCurrent: { w.read("observation"); return true },
        scopeCurrent: { w.read("scope"); return true },
        foreground: { w.read("foreground"); return true },
        freshBinding: { w.read("binding"); return B })
}

/// `opaqueRecheck`: the recheck is one read that answers "safe" whatever
/// lands during it (as a recheck that does not look again after its own last
/// read would), and the focus routine is given no halt, so only the
/// dispatch's own standing check can catch it.
func run(_ action: HaejoLiveAction, needsFocus: Bool, focused: Bool,
         inject: (read: String, nth: Int, what: String)? = nil, opaqueRecheck: Bool = false) -> [String: Any] {
    let w = World()
    w.focused = focused
    w.inject = inject
    let guardrail = guardFor(w)
    let halted = { guardrail.standing(epoch: E) }
    let focusHalted: () -> String? = opaqueRecheck ? { nil } : halted
    let io = HaejoLiveIO(
        recheck: opaqueRecheck ? { w.read("recheck"); return nil } : { guardrail.problem(epoch: E, binding: B) },
        halted: halted,
        needsFocus: needsFocus,
        isFocused: { w.read("is_focused"); return w.focused },
        // The real quiet-focus routine, with the caret and the focus read faked.
        focusQuietly: {
            HaejoLiveFocus.quietly(length: 5, halted: focusHalted, place: { length in
                precondition(length == 5)
                w.events.append("CARET"); return true
            }, focused: {
                w.read("focus_wait")
                if w.counts["focus_wait"] == focusTurn { w.focused = true }
                return w.focused
            }, now: { w.clock }, wait: 0.3, pause: { w.clock += 0.02 })
        },
        focusIsExact: { w.read("focus_exact"); return w.focused },
        activated: { w.read("activated"); return false },
        write: { value in w.events.append("WRITE"); w.value = value; return .success },
        read: { w.read("readback"); return w.value },
        press: { w.events.append("PRESS"); return .success },
        settle: { _, done in done() })
    var reply = HaejoLiveDispatch.perform(action, epoch: E, obsID: "o1", io: io)
    reply["events"] = w.events
    reply["carets"] = w.events.filter { $0 == "CARET" }.count
    reply["writes"] = w.events.filter { $0 == "WRITE" }.count
    reply["presses"] = w.events.filter { $0 == "PRESS" }.count
    return reply
}

let setA = HaejoLiveAction.setAmount(index: 1, digits: "12000")
let pressS = HaejoLiveAction.press(index: 2)
let cases: [(name: String, action: HaejoLiveAction, needsFocus: Bool, focused: Bool)] = [
    ("set_native", setA, false, false),
    ("set_web_unfocused", setA, true, false),
    ("set_web_focused", setA, true, true),
    ("press", pressS, false, false),
]

var out: [String: Any] = [:]
var normal: [String: Any] = [:]
var injected: [String: Any] = [:]
for c in cases {
    let base = run(c.action, needsFocus: c.needsFocus, focused: c.focused)
    normal[c.name] = base
    let events = base["events"] as! [String]
    // Every read before the last mutation (the write or the press).
    let last = events.lastIndex { $0 == "WRITE" || $0 == "PRESS" } ?? events.count
    for event in events[..<last] where !mutations.contains(event) {
        let parts = event.split(separator: "#")
        let name = String(parts[0]), nth = Int(parts[1])!
        for what in kinds {
            injected["\(c.name)/\(event)/\(what)"] = run(c.action, needsFocus: c.needsFocus, focused: c.focused,
                                                         inject: (name, nth, what))
        }
    }
}
out["normal"] = normal
out["injected"] = injected

// The same, with a recheck that cannot see what lands during itself: the
// dispatch's own standing check is what stops the caret, write or press.
var opaque: [String: Any] = [:]
for c in cases {
    let base = run(c.action, needsFocus: c.needsFocus, focused: c.focused, opaqueRecheck: true)
    opaque["\(c.name)/normal"] = base
    let events = base["events"] as! [String]
    for event in events where event.hasPrefix("recheck#") {
        let nth = Int(event.split(separator: "#")[1])!
        for what in kinds {
            opaque["\(c.name)/\(event)/\(what)"] = run(c.action, needsFocus: c.needsFocus, focused: c.focused,
                                                       inject: ("recheck", nth, what), opaqueRecheck: true)
        }
    }
}
out["opaque_recheck"] = opaque

// The quiet focus routine alone: `halts` lists which calls of `halted`
// (1-based) report a halt; the page reports focus on turn `focusAt`.
func quiet(length: Int = 5, halts: Set<Int> = [], focusAt: Int? = 3, places: Bool = true) -> [String: Any] {
    var asks = 0, placed = 0, turns = 0, pauses = 0
    var clock = 0.0
    let ok = HaejoLiveFocus.quietly(length: length, halted: {
        asks += 1; return halts.contains(asks) ? "aborted_by_user" : nil
    }, place: { _ in placed += 1; return places }, focused: {
        turns += 1; return focusAt.map { turns >= $0 } ?? false
    }, now: { clock }, wait: 0.3, pause: { pauses += 1; clock += 0.02 })
    return ["ok": ok, "asks": asks, "placed": placed, "turns": turns, "pauses": pauses]
}
out["focus_quietly"] = [
    "normal": quiet(),
    "halt_before_caret": quiet(halts: [1]),
    "halt_first_turn": quiet(halts: [2]),
    "halt_mid_wait": quiet(halts: [3]),
    "halt_after_focus": quiet(halts: [5]),
    "never_focused": quiet(focusAt: nil),
    "caret_refused": quiet(places: false),
    "negative_length": quiet(length: -1),
]

// The guard alone: a stop during its very last read still wins, and the
// standing conditions report in a fixed order.
do {
    let w = World()
    w.inject = ("foreground", 2, "stop")
    out["guard_last_read_stop"] = guardFor(w).problem(epoch: E, binding: B) ?? "ok"
    let d = World()
    d.inject = ("foreground", 2, "deadline")
    out["guard_last_read_deadline"] = guardFor(d).problem(epoch: E, binding: B) ?? "ok"
    let quiet = HaejoLiveGuard(stopped: { false }, callerGone: { false }, currentEpoch: { E },
                               observationCurrent: { true }, scopeCurrent: { true }, foreground: { true },
                               freshBinding: { B })
    out["guard_ok"] = quiet.problem(epoch: E, binding: B) ?? "ok"
    out["standing_ok"] = quiet.standing(epoch: E) ?? "ok"
    out["standing_epoch"] = quiet.standing(epoch: String(repeating: "f", count: 32)) ?? "ok"
    let both = HaejoLiveGuard(stopped: { true }, callerGone: { false }, inputDeadlinePassed: { true }, currentEpoch: { E },
                              observationCurrent: { true }, scopeCurrent: { true }, freshBinding: { B })
    out["standing_stop_before_deadline"] = both.standing(epoch: E) ?? "ok"
    let late = HaejoLiveGuard(stopped: { false }, callerGone: { false }, inputDeadlinePassed: { true }, currentEpoch: { E },
                              observationCurrent: { true }, scopeCurrent: { true }, freshBinding: { B })
    out["standing_deadline"] = late.standing(epoch: E) ?? "ok"
    // The directive's own lifetime stays its own check, ahead of the input deadline.
    let ended = HaejoLiveGuard(stopped: { false }, callerGone: { false }, expired: { true }, inputDeadlinePassed: { true },
                               currentEpoch: { E }, observationCurrent: { true }, scopeCurrent: { true }, freshBinding: { B })
    out["standing_session_expired"] = ended.standing(epoch: E) ?? "ok"
}

// The input deadline as the session sets it: min(click, began + lease cap),
// then moved only by a card's actual wait (as ParallelSession and
// NativeApproval.onWaited do), or the raw click deadline without one.
func requestDeadline(click: Double?, began: Double = 0, lease: Double = 30, waited: [Double] = []) -> Double {
    min(click ?? .infinity, began + lease) + waited.reduce(0, +)
}
func passed(_ now: Double, request: Double?, click: Double?) -> Bool {
    HaejoLiveGuard.inputDeadlinePassed(now: now, request: request, click: click)
}
let normalRequest = requestDeadline(click: 10)
let waitedRequest = requestDeadline(click: 10, waited: [12, 8])
out["input_deadline"] = [
    "normal_before": passed(9.99, request: normalRequest, click: 10),
    "normal_at": passed(10, request: normalRequest, click: 10),
    "waited_value": waitedRequest,
    "waited_inside": passed(25, request: waitedRequest, click: 10),
    "waited_at": passed(30, request: waitedRequest, click: 10),
    "lease_cap": passed(31, request: requestDeadline(click: 100), click: 100),
    "lease_cap_no_click": passed(31, request: requestDeadline(click: nil), click: nil),
    "fallback_before": passed(9.99, request: nil, click: 10),
    "fallback_at": passed(10, request: nil, click: 10),
    "none": passed(1_000_000, request: nil, click: nil),
    "unusable_clock": passed(.nan, request: normalRequest, click: 10),
]
// A dispatch whose request deadline was moved by a card's wait: the press
// still goes when only the raw click deadline is past, and is refused once
// the moved deadline passes during the recheck (stop still first).
func pressAt(_ times: [Double], request: Double?, click: Double?, stopAt: Int? = nil) -> [String: Any] {
    var reads = 0, presses = 0
    var now = times[0]
    let g = HaejoLiveGuard(
        stopped: { stopAt.map { reads >= $0 } ?? false }, callerGone: { false }, expired: { false },
        inputDeadlinePassed: { HaejoLiveGuard.inputDeadlinePassed(now: now, request: request, click: click) },
        currentEpoch: { E },
        observationCurrent: { true }, scopeCurrent: { true },
        foreground: { reads += 1; now = times[min(reads, times.count - 1)]; return true },
        freshBinding: { B })
    let io = HaejoLiveIO(recheck: { g.problem(epoch: E, binding: B) }, halted: { g.standing(epoch: E) },
                         write: { _ in .success }, read: { nil }, press: { presses += 1; return .success },
                         settle: { _, done in done() })
    var reply = HaejoLiveDispatch.perform(.press(index: 2), epoch: E, obsID: "o1", io: io)
    reply["presses"] = presses
    return reply
}
out["press_deadline"] = [
    "waited_raw_past": pressAt([20, 21, 22], request: waitedRequest, click: 10),
    "waited_passes_in_recheck": pressAt([29, 29.5, 30], request: waitedRequest, click: 10),
    "fallback_passes_in_recheck": pressAt([9, 9.5, 10], request: nil, click: 10),
    "stop_and_deadline": pressAt([29, 29.5, 30], request: waitedRequest, click: 10, stopAt: 2),
]

// The pinned window read again within the recheck budget.
func window(read: CGRect?, observed: CGRect = CGRect(x: 100, y: 50, width: 800, height: 600),
            start: Double = 0, deadline: Double = 1, takes: Double = 0,
            stopBefore: Bool = false, stopDuring: Bool = false) -> [String: Any] {
    var clock = start, stop = stopBefore
    var asked: [Double] = []
    let fresh = HaejoLiveGuard.window(7, read: { node, timeout in
        precondition(node == 7)
        asked.append(Double(timeout)); clock += takes
        if stopDuring { stop = true }
        return read
    }, observed: observed, now: { clock }, deadline: deadline, stopped: { stop })
    return ["ok": fresh != nil, "reads": asked.count, "timeouts": asked,
            "frame": fresh.map { HaejoLive.rect($0) } ?? []]
}
let seen = CGRect(x: 100, y: 50, width: 800, height: 600)
out["window"] = [
    "same": window(read: seen),
    "subpixel": window(read: CGRect(x: 100.3, y: 49.8, width: 800.2, height: 599.9)),
    "moved": window(read: seen.offsetBy(dx: 1, dy: 0)),
    "resized": window(read: CGRect(x: 100, y: 50, width: 800, height: 400)),
    "missing": window(read: nil),
    "empty": window(read: CGRect(x: 100, y: 50, width: 0, height: 0)),
    "late": window(read: seen, takes: 1.5),
    "near_deadline": window(read: seen, start: 0.9),
    "stopped_during": window(read: seen, stopDuring: true),
    "stopped_before": window(read: seen, stopBefore: true),
    "no_budget": window(read: seen, start: 1),
    "observed_unusable": window(read: CGRect(x: 0, y: 0, width: 0, height: 0),
                                observed: CGRect(x: 0, y: 0, width: 0, height: 0)),
]

// Strict focus from the page evidence the binding was made on.
func item(_ kind: HaejoLiveKind?, web: Bool = false, area: Int = 0, page: String? = nil) -> HaejoLiveItem {
    var facts = HaejoLiveFacts()
    facts.web = web; facts.webArea = area; facts.page = page
    return HaejoLiveItem(index: 1, facts: facts, kind: kind, binding: B, value: "", pairedIndex: nil)
}
out["needs_focus"] = [
    "native": HaejoLiveDispatch.needsFocus(item(.amount)),
    "web": HaejoLiveDispatch.needsFocus(item(.amount, web: true, area: 9, page: "http://127.0.0.1:8080/expense")),
    "area_only": HaejoLiveDispatch.needsFocus(item(.amount, area: 9)),
    "page_only": HaejoLiveDispatch.needsFocus(item(.amount, page: "http://127.0.0.1:8080/expense")),
    "submit": HaejoLiveDispatch.needsFocus(item(.submit, web: true, area: 9, page: "http://127.0.0.1:8080/expense")),
    "unbound": HaejoLiveDispatch.needsFocus(item(nil, web: true, area: 9)),
]

print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
