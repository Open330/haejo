// Headless checks for the read-only survey wire in setup/LiveChannel.swift,
// compiled with -D HAEJO_LIVE_CHANNEL_TESTING. Every child is a synthetic fake
// script from the test's temporary directory; no launcher, GUI, helper,
// accessibility or permission is used.
import CoreGraphics
import Foundation

nonisolated(unsafe) var failures = 0  // main-thread fixture
func check(_ condition: @autoclosure () -> Bool, _ message: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(message)") }
}

let directory = CommandLine.arguments[1]
let epochA = String(repeating: "a", count: 32)
let token = String(repeating: "b", count: 32)

extension Result {
    var failureValue: Failure? { if case .failure(let f) = self { return f }; return nil }
}

func parse(_ text: String) -> Result<LiveReply, LiveChannelFault> {
    LiveChannelWire.parseReply(Data(text.utf8), epoch: epochA)
}

func object(_ fields: [String: Any]) -> String {
    var all = fields
    if all["epoch"] == nil { all["epoch"] = epochA }
    let data = try! JSONSerialization.data(withJSONObject: all, options: [.sortedKeys])
    return String(decoding: data, as: UTF8.self)
}

func with(_ base: [String: Any], _ changes: [String: Any?]) -> [String: Any] {
    var result = base
    for (key, value) in changes { result[key] = value }
    return result
}

let counts: [String: Any] = ["button": 5, "link": 2, "search": 1, "text": 3, "checkbox": 0, "radio": 0, "popup": 1]
let counted: [String: Any] = ["state": "surveyed", "reason": "survey_counted", "kind": "survey", "counts": counts,
                              "ordered": ["button", "link", "search", "text", "popup"],
                              "window_frame": [0, 25, 1280, 875]]
let marked = with(counted, ["reason": "survey_marked", "mark_kind": "button",
                            "marks": [[1, 40, 120, 80, 24], [3, 130, 120, 80, 24], [5, 40, 300, 96, 24]]])

// MARK: pure wire rules

@MainActor func wireChecks() {
    if case .success(let reply) = parse(object(counted)) {
        check(reply.state == "surveyed" && reply.kind == "survey" && reply.reason == "survey_counted"
              && reply.surveyCounts == ["button": 5, "link": 2, "search": 1, "text": 3, "checkbox": 0, "radio": 0,
                                        "popup": 1]
              && reply.surveyOrdered == ["button", "link", "search", "text", "popup"]
              && reply.windowFrame == CGRect(x: 0, y: 25, width: 1280, height: 875)
              && reply.markKind == nil && reply.marks == nil && reply.targetFrame == nil && reply.token == nil
              && reply.label == nil && reply.number == nil && reply.direction == nil, "counted \(reply)")
    } else { check(false, "counted parses") }
    if case .success(let reply) = parse(object(marked)) {
        check(reply.markKind == "button"
              && reply.marks == [[1, 40, 120, 80, 24], [3, 130, 120, 80, 24], [5, 40, 300, 96, 24]], "marked \(reply)")
    } else { check(false, "marked parses") }

    // Accepted edge shapes.
    let zeros: [String: Any] = ["button": 0, "link": 0, "search": 0, "text": 0, "checkbox": 0, "radio": 0, "popup": 0]
    let full200: [String: Any] = ["button": 200, "link": 200, "search": 200, "text": 200, "checkbox": 200,
                                  "radio": 200, "popup": 200]
    let accepted: [(String, [String: Any])] = [
        ("all zero, nothing ordered", with(counted, ["counts": zeros, "ordered": []])),
        ("counts at 200, every role ordered", with(counted, ["counts": full200, "ordered": LiveChannelWire.surveyRoles])),
        ("positive but not ordered", with(counted, ["ordered": ["link"]])),
        ("negative integer window", with(counted, ["window_frame": [-100, -5, 800, 600]])),
        ("smallest window", with(counted, ["counts": zeros, "ordered": [], "window_frame": [0, 0, 1, 1]])),
        ("twelve marks", with(marked, ["counts": full200, "ordered": ["popup"], "mark_kind": "popup",
                                       "marks": (1...12).map { [$0, 10 * $0, 30, 8, 8] }])),
        ("gap numbers", with(marked, ["marks": [[2, 40, 120, 80, 24]]])),
        ("number equals count", with(marked, ["marks": [[5, 40, 120, 80, 24]]])),
        ("touching edges", with(marked, ["marks": [[1, 0, 25, 4, 4], [2, 4, 25, 4, 4], [3, 0, 29, 4, 4]]])),
        ("window corners", with(marked, ["marks": [[1, 0, 25, 4, 4], [2, 1276, 896, 4, 4]]])),
        ("one-item role", with(marked, ["mark_kind": "search", "marks": [[1, 40, 120, 80, 24]]])),
    ]
    for (name, fields) in accepted { check(parse(object(fields)).failureValue == nil, "accepted \(name)") }
    for (state, reason) in [("held", "snapshot_incomplete"), ("held", "survey_none"), ("held", "survey_order_unclear"),
                            ("stopped", "stop_heard"), ("error", "observe_failed")] {
        let plain = parse(object(["state": state, "reason": reason, "kind": "survey"]))
        check((try? plain.get()).map { $0.surveyCounts == nil && $0.marks == nil } == true, "plain \(state)/\(reason)")
    }
    let old = LiveReply.failure(.timeout)
    check(old.surveyCounts == nil && old.surveyOrdered == nil && old.markKind == nil && old.marks == nil, "old init")

    var refused: [(String, String)] = []
    func refuse(_ name: String, _ fields: [String: Any]) { refused.append((name, object(fields))) }
    // Exact key sets.
    for key in counted.keys { refuse("counted without \(key)", with(counted, [key: nil])) }
    for key in marked.keys { refuse("marked without \(key)", with(marked, [key: nil])) }
    for (key, value) in [("label", "x"), ("amount", 1), ("previous", 1), ("row", 1), ("number", 1),
                         ("reference", String(repeating: "0", count: 64)), ("token", token),
                         ("target_frame", [40, 120, 80, 24]), ("direction", "down"), ("scroll_from", 1),
                         ("scroll_to", 2), ("value", "x"), ("names", ["x"]), ("total", 12)] as [(String, Any)] {
        refuse("counted with \(key)", with(counted, [key: value]))
        refuse("marked with \(key)", with(marked, [key: value]))
        refuse("held with \(key)", ["state": "held", "reason": "survey_none", "kind": "survey", key: value])
    }
    refuse("counted with mark_kind only", with(counted, ["mark_kind": "button"]))
    refuse("counted with marks only", with(counted, ["marks": [[1, 40, 120, 80, 24]]]))
    refuse("marked reason without marks", with(counted, ["reason": "survey_marked"]))
    refuse("counted reason with marks", with(marked, ["reason": "survey_counted"]))
    for reason in ["survey_done", "ok", "target_located", "survey_none"] {
        refuse("surveyed reason \(reason)", with(counted, ["reason": reason]))
    }
    // State and kind pairing.
    for kind in ["set_amount", "submit", "flow", "locate", "scroll"] {
        refuse("surveyed as \(kind)", with(counted, ["kind": kind]))
        refuse("marked as \(kind)", with(marked, ["kind": kind]))
    }
    refuse("surveyed without kind", with(counted, ["kind": nil]))
    for state in ["preview", "located", "confirm", "verified", "dispatched", "unknown"] {
        var fields: [String: Any] = ["state": state, "reason": "ok", "kind": "survey"]
        if state == "confirm" { fields["token"] = token }
        refuse("survey kind on \(state)", fields)
        refuse("survey fields on \(state)", with(counted, ["state": state]))
    }
    refuse("held survey with window", ["state": "held", "reason": "snapshot_incomplete", "kind": "survey",
                                       "window_frame": [0, 0, 10, 10]])
    // Survey fields never leak onto other kinds, states, or kind-less frames.
    for kind in ["set_amount", "submit", "flow", "locate", "scroll", nil] as [String?] {
        for (key, value) in [("counts", counts), ("ordered", ["button"]), ("mark_kind", "button"),
                             ("marks", [[1, 40, 120, 80, 24]])] as [(String, Any)] {
            for state in ["preview", "held", "located", "verified", "error"] {
                var fields: [String: Any] = ["state": state, "reason": "ok", key: value]
                if let kind { fields["kind"] = kind }
                refuse("\(kind ?? "nil") \(state) \(key)", fields)
            }
        }
    }
    // counts: exactly seven roles, genuine ints 0...200.
    refuse("counts missing role", with(counted, ["counts": with(counts, ["radio": nil])]))
    refuse("counts extra role", with(counted, ["counts": with(counts, ["image": 1])]))
    refuse("counts total", with(counted, ["counts": with(counts, ["total": 13])]))
    for value in [201, -1, 1.5, 5.0001, true, false, "5", NSNull(), [5]] as [Any] {
        refuse("count \(value)", with(counted, ["counts": with(counts, ["button": value])]))
    }
    refuse("counts array", with(counted, ["counts": [5, 2, 1, 3, 0, 0, 1]]))
    refuse("counts string", with(counted, ["counts": "x"]))
    // ordered: fixed order, no duplicates, positive counts only.
    for (name, value) in [("reversed", ["link", "button"]), ("duplicate", ["button", "button"]),
                          ("zero count", ["button", "checkbox"]), ("unknown role", ["button", "image"]),
                          ("upper", ["Button"]), ("number", [1]), ("null", [NSNull()]), ("string", "button"),
                          ("eight", ["button", "link", "search", "text", "checkbox", "radio", "popup", "popup"])]
        as [(String, Any)] {
        refuse("ordered \(name)", with(counted, ["ordered": value]))
        refuse("marked ordered \(name)", with(marked, ["ordered": value]))
    }
    // mark_kind: a member of ordered.
    for value in ["checkbox", "image", "", "Button", 1, NSNull()] as [Any] {
        refuse("mark_kind \(value)", with(marked, ["mark_kind": value]))
    }
    refuse("mark_kind not ordered", with(marked, ["ordered": ["link"], "mark_kind": "button"]))
    // marks: 1...min(12, count) rows of five genuine ints, rising numbers, inside, apart, sides >= 4.
    let tooMany = (1...13).map { [$0, 10 * $0, 30, 8, 8] }
    refuse("thirteen marks", with(marked, ["counts": full200, "ordered": ["popup"], "mark_kind": "popup",
                                           "marks": tooMany]))
    refuse("more rows than count", with(marked, ["mark_kind": "search",
                                                 "marks": [[1, 40, 120, 80, 24], [2, 130, 120, 80, 24]]]))
    let badMarks: [(String, Any)] = [
        ("empty", [] as [Any]), ("not array", "1,2"), ("object", ["1": [40, 120, 80, 24]]),
        ("row of four", [[1, 40, 120, 80]]), ("row of six", [[1, 40, 120, 80, 24, 0]]),
        ("number zero", [[0, 40, 120, 80, 24]]), ("number past count", [[6, 40, 120, 80, 24]]),
        ("number past twelve", [[13, 40, 120, 80, 24]]),
        ("repeated number", [[1, 40, 120, 80, 24], [1, 130, 120, 80, 24]]),
        ("falling number", [[3, 40, 120, 80, 24], [2, 130, 120, 80, 24]]),
        ("double number", [[1.0001, 40, 120, 80, 24]]), ("bool number", [[true, 40, 120, 80, 24]]),
        ("string number", [["1", 40, 120, 80, 24]]), ("double x", [[1, 40.5, 120, 80, 24]]),
        ("bool w", [[1, 40, 120, true, 24]]), ("null h", [[1, 40, 120, 80, NSNull()]]),
        ("width 3", [[1, 40, 120, 3, 24]]), ("height 0", [[1, 40, 120, 80, 0]]), ("negative w", [[1, 40, 120, -8, 24]]),
        ("left of window", [[1, -1, 120, 80, 24]]), ("above window", [[1, 40, 24, 80, 24]]),
        ("right of window", [[1, 1201, 120, 80, 24]]), ("below window", [[1, 40, 877, 80, 24]]),
        ("outside far", [[1, 5000, 5000, 80, 24]]), ("huge", [[1, 40, 120, 100_001, 24]]),
        ("overlap", [[1, 40, 120, 80, 24], [2, 100, 130, 80, 24]]),
        ("contained", [[1, 40, 120, 80, 24], [2, 50, 125, 10, 10]]),
        ("same rect", [[1, 40, 120, 80, 24], [2, 40, 120, 80, 24]]),
        ("overlap first and third", [[1, 40, 120, 80, 24], [2, 400, 120, 80, 24], [3, 60, 130, 8, 8]]),
        ("nested row", [[[1, 40, 120, 80, 24]]]),
    ]
    for (name, value) in badMarks { refuse("marks \(name)", with(marked, ["marks": value])) }
    refuse("window missing", with(marked, ["window_frame": nil]))
    refuse("window null", with(counted, ["window_frame": NSNull()]))
    refuse("window zero", with(counted, ["window_frame": [0, 0, 0, 10]]))
    refuse("window three", with(counted, ["window_frame": [0, 0, 10]]))
    refuse("window bool", with(counted, ["window_frame": [0, 0, true, 10]]))
    // window_frame: four genuine ints, |x|, |y| <= 1e6, 1...100_000 a side, as
    // the launcher's intRect and Python's int_rect; on both survey shapes.
    let badWindows: [(String, Any)] = [
        ("fractional x", [-100.5, 0, 800, 600]), ("fractional y", [0, 25.25, 1280, 875]),
        ("fractional w", [0, 25, 1280.5, 875]), ("fractional h", [0, 25, 1280, 875.75]),
        ("bool x", [true, 25, 1280, 875]), ("bool y", [0, false, 1280, 875]), ("bool h", [0, 25, 1280, true]),
        ("string", ["0", 25, 1280, 875]), ("null", [NSNull(), 25, 1280, 875]), ("nested", [[0], 25, 1280, 875]),
        ("five", [0, 25, 1280, 875, 1]), ("empty", [] as [Any]), ("object", ["x": 0]), ("text", "0,25,1280,875"),
        ("negative w", [0, 25, -1280, 875]), ("zero h", [0, 25, 1280, 0]),
        ("x past bound", [1_000_001, 25, 1280, 875]), ("y past bound", [0, -1_000_001, 1280, 875]),
        ("w past bound", [0, 25, 100_001, 875]), ("h past bound", [0, 25, 1280, 100_001]),
    ]
    for (name, value) in badWindows {
        refuse("counted window \(name)", with(counted, ["window_frame": value]))
        refuse("marked window \(name)", with(marked, ["window_frame": value]))
    }
    // Spellings JSONSerialization never writes from Swift values: integral
    // doubles and exponents, and integers beyond Int64. Built as raw text.
    let countedText = object(counted), markedText = object(marked)
    let windowText = "\"window_frame\":[0,25,1280,875]"
    check(countedText.contains(windowText) && markedText.contains(windowText), "window spelling")
    for raw in ["[0.0,25,1280,875]", "[0,25,1280,875.0]", "[1.0,25,1280,875]", "[0,25.0,1280,875]",
                "[0,25,1280.0,875]", "[0,25,1e3,875]", "[0,25,1.28E3,875]", "[0,2.5e1,1280,875]",
                "[18446744073709551615,25,1280,875]", "[9223372036854775808,25,1280,875]",
                "[-9223372036854775809,25,1280,875]", "[0,25,1280,18446744073709551616]",
                "[0,25,1280,1e400]", "[0,-0.0,1280,875]"] {
        let replaced = "\"window_frame\":" + raw
        refused.append(("raw counted window \(raw)", countedText.replacingOccurrences(of: windowText, with: replaced)))
        refused.append(("raw marked window \(raw)", markedText.replacingOccurrences(of: windowText, with: replaced)))
    }
    let markText = "[1,40,120,80,24]"
    check(markedText.contains(markText), "mark spelling")
    for raw in ["[1.0,40,120,80,24]", "[1,40.0,120,80,24]", "[1,40,120,80.0,24]", "[1,40,120,80,2.4e1]",
                "[1e0,40,120,80,24]", "[1,18446744073709551615,120,80,24]"] {
        refused.append(("raw mark \(raw)", markedText.replacingOccurrences(of: markText, with: raw)))
    }
    check(countedText.contains("\"button\":5"), "count spelling")
    for raw in ["5.0", "5e0", "0.5e1", "18446744073709551621"] {
        refused.append(("raw count \(raw)", countedText.replacingOccurrences(of: "\"button\":5", with: "\"button\":" + raw)))
    }
    for (name, text) in refused {
        check(parse(text).failureValue == .malformedReply, "refused \(name): \(text.prefix(200))")
    }
    check(refused.count > 250, "refusal table size \(refused.count)")
    check(parse(object(with(counted, ["epoch": String(repeating: "c", count: 32)]))).failureValue == .staleReply,
          "stale epoch")
    check(parse(object(with(counted, ["epoch": epochA.uppercased()]))).failureValue == .malformedReply, "upper epoch")

    // The largest legal marked reply stays far below the unchanged 16 KiB line bound.
    check(LiveChannelWire.maxReplyBytes == 16 * 1024, "reply bound unchanged")
    let widest = with(marked, ["counts": full200, "ordered": LiveChannelWire.surveyRoles, "mark_kind": "checkbox",
                               "window_frame": [-1_000_000, -1_000_000, 100_000, 100_000],
                               "marks": (1...12).map { [$0, -1_000_000 + 8_000 * ($0 - 1), -999_999, 7_999, 99_999] }])
    let widestText = object(widest)
    check(parse(widestText).failureValue == nil && widestText.utf8.count < 2048, "widest legal \(widestText.utf8.count)")

    // Oversize: a survey line is bounded like every reply, at exactly 16 KiB,
    // whatever pads it (the launcher's maxReplyFrameBytes is the same bound).
    func padded(_ text: String, to bytes: Int) -> String {
        "{" + String(repeating: " ", count: bytes - text.utf8.count) + text.dropFirst()
    }
    for text in [countedText, markedText, widestText] {
        let atBound = padded(text, to: LiveChannelWire.maxReplyBytes)
        let over = padded(text, to: LiveChannelWire.maxReplyBytes + 1)
        check(atBound.utf8.count == 16 * 1024 && parse(atBound).failureValue == nil, "survey at the bound parses")
        check(over.utf8.count == 16 * 1024 + 1 && parse(over).failureValue == .replyTooLarge, "survey over the bound")
        check(parse(padded(text, to: 1 << 20)).failureValue == .replyTooLarge, "survey far over the bound")
    }
}

// MARK: session rules with fake children

// Long enough for a fake child to start on a busy machine; the app's own 30 s limits are separate.
let fast = LiveChannelTiming(entry: 5, result: 5, card: 1.5, total: 15, closeGrace: 0.2, killGrace: 0.3)

func trust(_ name: String) -> LiveChannelTrust {
    let path = LiveChannelLaunch.realPath(directory + "/" + name) ?? "/nonexistent"
    return LiveChannelTrust(resolve: { .success(path) },
                            verify: { pid, _ in LiveChannelLaunch.executablePath(pid) != nil })
}

@MainActor func spin(_ seconds: Double, until done: () -> Bool = { false }) {
    let end = Date().addingTimeInterval(seconds)
    while Date() < end && !done() { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.01)) }
}

@MainActor final class Recorder { var replies: [LiveReply] = [] }

@MainActor func run(_ script: String, final: Bool = true, press: Bool = true) -> [LiveReply] {
    let channel = LiveChannel(testingTrust: trust(script), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { reply in
        log.replies.append(reply)
        if press, reply.state == "confirm", let t = reply.token { channel.confirm(token: t) }
    }
    if final { channel.final("버튼에 번호 붙여 줘") }
    spin(16) { channel.testingEpoch == nil }
    spin(0.3)
    channel.cancel()  // bounded: whatever happened, nothing stays open
    return log.replies
}

func states(_ replies: [LiveReply]) -> [String] { replies.map { "\($0.state)/\($0.reason)" } }

@MainActor func sessionChecks() {
    let plain = run("survey_counted")
    check(states(plain) == ["surveyed/survey_counted"], "counted \(states(plain))")
    check(plain.first?.surveyCounts?["button"] == 5 && plain.first?.marks == nil, "counted fields")

    // Decisive: the fake's later preview, survey and error stay hidden.
    let marks = run("survey_marked")
    check(states(marks) == ["surveyed/survey_marked"], "marked \(states(marks))")
    check(marks.first?.markKind == "button" && marks.first?.marks?.map { $0[0] } == [1, 3, 5], "marked fields")

    let held = run("survey_held")
    check(states(held) == ["held/survey_order_unclear"] && held.first?.kind == "survey", "held \(states(held))")

    let faults: [(String, LiveChannelFault, Bool)] = [
        ("survey_before_final", .unexpectedReply, false),  // a partial never surveys
        ("survey_while_card", .unexpectedReply, true),     // nothing replaces a shown card
        ("survey_after_press", .unexpectedReply, true),    // never an outcome of a press
        ("survey_held_while_card", .unexpectedReply, true),// another kind's refusal on a scroll card
        ("survey_bad", .malformedReply, true),
        ("survey_leak", .malformedReply, true),            // survey fields on a located reply
        ("survey_oversize", .replyTooLarge, true),         // past the 16 KiB line bound
        ("survey_float_window", .malformedReply, true),    // window 1.0 is not a genuine int
    ]
    for (script, fault, final) in faults {
        let replies = run(script, final: final, press: script == "survey_after_press")
        check(replies.last?.state == "error" && replies.last?.reason == fault.rawValue,
              "\(script): expected \(fault.rawValue), got \(states(replies))")
        check(replies.filter { $0.state == "error" }.count == 1, "\(script): one error")
        check(!replies.contains { $0.state == "surveyed" }, "\(script): no survey shown")
    }

    // Cancelled while the survey is being read: the late result is dropped.
    let channel = LiveChannel(testingTrust: trust("survey_slow"), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    channel.final("이 화면에 뭐가 있어?")
    spin(0.25)
    channel.cancel()
    spin(0.8)
    check(log.replies.isEmpty, "cancel before the result: nothing shown \(states(log.replies))")

    // A new directive after a survey starts clean and still gets its own reply.
    let again = run("survey_counted")
    check(states(again) == ["surveyed/survey_counted"], "second directive \(states(again))")

    spin(4) { LiveChannelChild.unreaped.isEmpty }
    check(LiveChannelChild.unreaped.isEmpty, "every fake child reaped")
}

MainActor.assumeIsolated {
    wireChecks()
    sessionChecks()
}
if failures == 0 { print("live-survey-channel-pass") } else { print("failures: \(failures)"); exit(1) }
