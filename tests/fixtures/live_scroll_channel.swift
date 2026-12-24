// Headless checks for the vertical scroll wire in setup/LiveChannel.swift,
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
let e = "\"epoch\":\"\(epochA)\""

extension Result {
    var failureValue: Failure? { if case .failure(let f) = self { return f }; return nil }
}

func parse(_ text: String) -> Result<LiveReply, LiveChannelFault> {
    LiveChannelWire.parseReply(Data(text.utf8), epoch: epochA)
}

func object(_ fields: [String: Any]) -> String {
    var all = fields
    all["epoch"] = epochA
    let data = try! JSONSerialization.data(withJSONObject: all, options: [.sortedKeys])
    return String(decoding: data, as: UTF8.self)
}

let card: [String: Any] = ["state": "confirm", "reason": "awaiting_scroll_confirmation", "kind": "scroll",
                           "token": token, "direction": "down", "scroll_from": 420, "scroll_to": 520,
                           "window_frame": [0, 25, 1280, 875], "target_frame": [0, 77, 1280, 823]]
let verified: [String: Any] = ["state": "verified", "reason": "scroll_matched", "kind": "scroll",
                               "direction": "down", "scroll_from": 420, "scroll_to": 520]

func with(_ base: [String: Any], _ changes: [String: Any?]) -> [String: Any] {
    var result = base
    for (key, value) in changes { result[key] = value }
    return result
}

// MARK: pure wire rules

@MainActor func wireChecks() {
    // Target rule: top/bottom force the ends, up/down move 100 clamped, never a no-op.
    let rules: [(String, Int, Int?)] = [
        ("top", 420, 0), ("top", 1, 0), ("top", 0, nil), ("bottom", 420, 1000), ("bottom", 999, 1000),
        ("bottom", 1000, nil), ("down", 420, 520), ("down", 950, 1000), ("down", 900, 1000), ("down", 1000, nil),
        ("up", 420, 320), ("up", 50, 0), ("up", 100, 0), ("up", 0, nil), ("down", 0, 100), ("up", 1000, 900),
        ("left", 420, nil), ("page", 420, nil), ("down", -1, nil), ("up", 1001, nil), ("Down", 420, nil),
    ]
    for (direction, from, to) in rules {
        check(LiveChannelWire.scrollTarget(direction: direction, from: from) == to, "target \(direction) \(from)")
    }

    // Exact card: every field decoded, nothing else.
    if case .success(let reply) = parse(object(card)) {
        let expected = LiveReply(state: "confirm", reason: "awaiting_scroll_confirmation", kind: "scroll", token: token,
                                 label: nil, amount: nil, previous: nil, row: nil,
                                 windowFrame: CGRect(x: 0, y: 25, width: 1280, height: 875),
                                 targetFrame: CGRect(x: 0, y: 77, width: 1280, height: 823), number: nil,
                                 direction: "down", scrollFrom: 420, scrollTo: 520)
        check(reply == expected, "scroll card \(reply)")
    } else { check(false, "scroll card parses") }
    for (direction, from, to) in [("top", 420, 0), ("bottom", 0, 1000), ("up", 70, 0), ("down", 999, 1000)] {
        let moved = with(card, ["direction": direction, "scroll_from": from, "scroll_to": to])
        check(parse(object(moved)).failureValue == nil, "legal card \(direction) \(from)->\(to)")
        let done = with(verified, ["direction": direction, "scroll_from": from, "scroll_to": to])
        check(parse(object(done)).failureValue == nil, "legal verified \(direction) \(from)->\(to)")
    }
    if case .success(let reply) = parse(object(verified)) {
        check(reply.state == "verified" && reply.kind == "scroll" && reply.direction == "down"
              && reply.scrollFrom == 420 && reply.scrollTo == 520 && reply.token == nil && reply.windowFrame == nil,
              "verified frame \(reply)")
    } else { check(false, "scroll verified parses") }
    let unknown: [String: Any] = ["state": "unknown", "reason": "dispatch_unknown", "kind": "scroll"]
    if case .success(let reply) = parse(object(unknown)) {
        check(reply.direction == nil && reply.scrollFrom == nil && reply.scrollTo == nil, "unknown carries no move")
    } else { check(false, "scroll unknown parses") }
    for (state, reason) in [("held", "scroll_area_ambiguous"), ("held", "already_at_top"), ("held", "scroll_incomplete"),
                            ("held", "scroll_area_not_front"), ("held", "scroll_not_supported"),
                            ("stopped", "already_at_bottom"), ("error", "target_changed"), ("error", "dispatch_refused")] {
        check(parse(object(["state": state, "reason": reason, "kind": "scroll"])).failureValue == nil,
              "plain scroll refusal \(state)/\(reason)")
    }
    // Old initializers and old frames still decode with the new fields nil.
    let old = LiveReply.failure(.timeout)
    check(old.direction == nil && old.scrollFrom == nil && old.scrollTo == nil, "old initializer")
    if case .success(let reply) = parse("{\(e),\"state\":\"preview\",\"reason\":\"listening\"}") {
        check(reply.direction == nil && reply.scrollFrom == nil && reply.scrollTo == nil, "preview has no move")
    } else { check(false, "preview parses") }

    var refused: [(String, String)] = []
    func refuse(_ name: String, _ fields: [String: Any]) { refused.append((name, object(fields))) }
    // Card: exact keys and reason.
    for key in card.keys { refuse("card without \(key)", with(card, [key: nil])) }
    for (key, value) in [("label", "x"), ("amount", 520), ("previous", 420), ("row", 1), ("number", 1),
                         ("reference", String(repeating: "0", count: 64)), ("pointer", [1, 2]), ("obs_id", "o-1"),
                         ("binding", String(repeating: "c", count: 64)), ("to", 520)] as [(String, Any)] {
        refuse("card with \(key)", with(card, [key: value]))
        refuse("verified with \(key)", with(verified, [key: value]))
        refuse("unknown with \(key)", with(unknown, [key: value]))
    }
    refuse("card reason", with(card, ["reason": "ready_to_scroll"]))
    refuse("card ready_to_set", with(card, ["reason": "ready_to_set"]))
    refuse("verified reason", with(verified, ["reason": "readback_matched"]))
    for key in verified.keys where key != "epoch" { refuse("verified without \(key)", with(verified, [key: nil])) }
    refuse("verified with token", with(verified, ["token": token]))
    refuse("verified with frames", with(verified, ["window_frame": [0, 0, 10, 10]]))
    refuse("verified with target frame", with(verified, ["target_frame": [0, 0, 10, 10]]))
    refuse("unknown with move", with(unknown, ["direction": "down", "scroll_from": 420, "scroll_to": 520]))
    refuse("unknown with frames", with(unknown, ["window_frame": [0, 0, 10, 10], "target_frame": [0, 0, 5, 5]]))
    refuse("held with direction", ["state": "held", "reason": "already_at_top", "kind": "scroll", "direction": "top"])
    refuse("error with frames", ["state": "error", "reason": "dispatch_refused", "kind": "scroll",
                                 "target_frame": [0, 0, 5, 5], "window_frame": [0, 0, 10, 10]])
    refuse("dispatched scroll", ["state": "dispatched", "reason": "click_delivered_unverified", "kind": "scroll"])
    refuse("located scroll", ["state": "located", "reason": "target_located", "kind": "scroll"])
    refuse("preview scroll", ["state": "preview", "reason": "listening", "kind": "scroll"])
    // Move values: genuine ints in range, legal for the direction, never a no-op.
    for (key, value) in [("scroll_from", 1001), ("scroll_from", -1), ("scroll_to", 1001), ("scroll_to", -100),
                         ("scroll_from", 420.5), ("scroll_to", 520.0001), ("scroll_from", "420"), ("scroll_to", true),
                         ("scroll_from", false), ("scroll_to", NSNull()), ("scroll_from", [420]),
                         ("direction", "Down"), ("direction", "left"), ("direction", "page"), ("direction", 1),
                         ("direction", ""), ("direction", NSNull())] as [(String, Any)] {
        refuse("card \(key)=\(value)", with(card, [key: value]))
        refuse("verified \(key)=\(value)", with(verified, [key: value]))
    }
    for (direction, from, to) in [("down", 420, 530), ("down", 420, 620), ("down", 420, 320), ("up", 420, 520),
                                  ("up", 420, 310), ("top", 420, 1000), ("top", 420, 10), ("top", 0, 0),
                                  ("bottom", 1000, 1000), ("bottom", 420, 999), ("down", 1000, 1000), ("up", 0, 0),
                                  ("down", 950, 1050), ("up", 50, -50), ("down", 420, 420)] {
        let move: [String: Any?] = ["direction": direction, "scroll_from": from, "scroll_to": to]
        refuse("card \(direction) \(from)->\(to)", with(card, move))
        refuse("verified \(direction) \(from)->\(to)", with(verified, move))
    }
    refuse("card frames null", with(card, ["window_frame": NSNull()]))
    refuse("card target frame zero", with(card, ["target_frame": [0, 0, 0, 10]]))
    refuse("card bad token", with(card, ["token": token.uppercased()]))
    // Scroll-only fields never ride on another kind or a kind-less frame.
    for kind in ["set_amount", "submit", "flow", "locate", nil] as [String?] {
        for (key, value) in [("direction", "down"), ("scroll_from", 420), ("scroll_to", 520)] as [(String, Any)] {
            for state in ["preview", "held", "verified", "dispatched", "error", "located"] {
                var fields: [String: Any] = ["state": state, "reason": "ok", key: value]
                if let kind { fields["kind"] = kind }
                refuse("\(kind ?? "nil") \(state) \(key)", fields)
            }
        }
        refuse("\(kind ?? "nil") card with move",
               with(card, ["kind": kind, "reason": "ready_to_set"]))
    }
    // A scroll card or verified frame dressed up as another kind.
    refuse("set_amount verified with move", with(verified, ["kind": "set_amount", "reason": "readback_matched"]))
    refuse("kind array", with(card, ["kind": ["scroll"]]))
    refuse("kind upper", with(card, ["kind": "Scroll"]))
    for (name, text) in refused {
        check(parse(text).failureValue == .malformedReply, "refused \(name): \(text.prefix(160))")
    }
    check(refused.count > 200, "refusal table size \(refused.count)")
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

/// Run one directive against a fake child; press the card (with its own token) when asked.
@MainActor func run(_ script: String, press: Bool = true, pressToken: String? = nil, final: Bool = true) -> [LiveReply] {
    let channel = LiveChannel(testingTrust: trust(script), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { reply in
        log.replies.append(reply)
        if press, reply.state == "confirm", let t = reply.token { channel.confirm(token: pressToken ?? t) }
    }
    if final { channel.final("아래로 조금 스크롤해 줘") }
    spin(16) { channel.testingEpoch == nil }
    spin(0.3)
    channel.confirm(token: token)  // after the end: ignored
    return log.replies
}

func states(_ replies: [LiveReply]) -> [String] { replies.map { "\($0.state)/\($0.reason)" } }

@MainActor func sessionChecks() {
    let happy = run("scroll_happy")
    check(states(happy) == ["confirm/awaiting_scroll_confirmation", "verified/scroll_matched"], "happy \(states(happy))")
    check(happy.first?.direction == "down" && happy.first?.scrollFrom == 420 && happy.first?.scrollTo == 520
          && happy.first?.targetFrame == CGRect(x: 0, y: 77, width: 1280, height: 823)
          && happy.first?.amount == nil && happy.first?.label == nil && happy.first?.row == nil, "card fields")
    check(happy.last?.kind == "scroll" && happy.last?.scrollTo == 520, "verified fields")

    let unknown = run("scroll_unknown")
    check(states(unknown) == ["confirm/awaiting_scroll_confirmation", "unknown/dispatch_unknown"], "unknown \(states(unknown))")
    check(unknown.last?.kind == "scroll" && unknown.last?.scrollTo == nil, "unknown has no move")

    let bareUnknown = run("scroll_bare_unknown")
    check(states(bareUnknown) == ["confirm/awaiting_scroll_confirmation", "unknown/dispatch_unknown"],
          "kind-less unknown after a scroll press \(states(bareUnknown))")

    let refusedAfterPress = run("scroll_refused")
    check(states(refusedAfterPress) == ["confirm/awaiting_scroll_confirmation", "error/target_changed"],
          "refusal after press \(states(refusedAfterPress))")

    // Each of these ends the directive with exactly one channel error and no success.
    let faults: [(String, LiveChannelFault, Bool)] = [
        ("scroll_dispatched", .malformedReply, true),       // dispatched is no scroll outcome
        ("scroll_bare_dispatched", .unexpectedReply, true), // nor a kind-less one after a scroll card
        ("scroll_bare_verified", .unexpectedReply, true),   // verified must be the scroll frame
        ("scroll_cross_verified", .unexpectedReply, true),  // set_amount success after a scroll card
        ("amount_cross_verified", .unexpectedReply, true),  // scroll success after a set_amount card
        ("scroll_other_move", .unexpectedReply, true),      // verified names another move than the card
        ("scroll_other_from", .unexpectedReply, true),
        ("scroll_card_cross_error", .unexpectedReply, false), // while the card is up, another kind's error
        ("scroll_second_card", .unexpectedReply, false),
        ("scroll_early_verified", .unexpectedReply, false),   // no card, no success
        ("scroll_bad_card", .malformedReply, false),
        ("scroll_card_before_final", .unexpectedReply, false),
    ]
    for (script, fault, press) in faults {
        let replies = run(script, press: press, final: script != "scroll_card_before_final")
        check(replies.last?.state == "error" && replies.last?.reason == fault.rawValue,
              "\(script): expected \(fault.rawValue), got \(states(replies))")
        check(replies.filter { $0.state == "error" }.count == 1, "\(script): one error")
        check(!replies.contains { $0.state == "verified" || $0.state == "dispatched" }, "\(script): no success shown")
    }

    // Not pressed in time: the card expires; a wrong token is never sent.
    let expired = run("scroll_happy", press: false)
    check(states(expired) == ["confirm/awaiting_scroll_confirmation", "error/expired"], "expired \(states(expired))")
    let wrong = run("scroll_happy", pressToken: String(repeating: "0", count: 32))
    check(states(wrong) == ["confirm/awaiting_scroll_confirmation", "error/expired"], "wrong token \(states(wrong))")

    // A plain scroll refusal after the final ends the directive with no card.
    let held = run("scroll_held")
    check(states(held) == ["held/already_at_bottom"] && held.first?.kind == "scroll", "held \(states(held))")

    // Cancel while the scroll card is up: no reply, nothing sent after.
    let channel = LiveChannel(testingTrust: trust("scroll_happy"), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    channel.final("맨 아래로 스크롤해 줘")
    spin(8) { !log.replies.isEmpty }
    channel.cancel()
    channel.confirm(token: token)
    spin(0.5)
    check(states(log.replies) == ["confirm/awaiting_scroll_confirmation"], "cancel during card \(states(log.replies))")

    spin(4) { LiveChannelChild.unreaped.isEmpty }
    check(LiveChannelChild.unreaped.isEmpty, "every fake child reaped")
}

MainActor.assumeIsolated {
    wireChecks()
    sessionChecks()
}
if failures == 0 { print("live-scroll-channel-pass") } else { print("failures: \(failures)"); exit(1) }
