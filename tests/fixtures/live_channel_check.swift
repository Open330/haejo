// Headless checks for setup/LiveChannel.swift, compiled with
// -D HAEJO_LIVE_CHANNEL_TESTING. Every child is a synthetic fake script from
// the test's temporary directory; no launcher, GUI, helper or permission is used.
import CoreGraphics
import Foundation

nonisolated(unsafe) var failures = 0  // main-thread fixture
func check(_ condition: @autoclosure () -> Bool, _ message: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(message)") }
}

let directory = CommandLine.arguments[1]
let markers = directory + "/markers"
let epochA = String(repeating: "a", count: 32)
let token = String(repeating: "b", count: 32)
let reference1 = String(repeating: "0123456789abcdef", count: 4)
let reference2 = String(repeating: "fedcba9876543210", count: 4)

func marker(_ name: String) -> Bool { FileManager.default.fileExists(atPath: markers + "/" + name) }

@MainActor func spin(_ seconds: Double, until done: () -> Bool = { false }) {
    let end = Date().addingTimeInterval(seconds)
    while Date() < end && !done() { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.01)) }
}

// Long enough for a fake child to start on a busy machine; the app's own limits are checked in wireChecks.
let fast = LiveChannelTiming(entry: 4, result: 4, card: 1, total: 12, closeGrace: 0.2, killGrace: 0.3)

func trust(_ name: String, resolveFails: Bool = false, verifyFails: Bool = false,
           resolveDelay: UInt32 = 0, verifyDelay: UInt32 = 0) -> LiveChannelTrust {
    let path = LiveChannelLaunch.realPath(directory + "/" + name) ?? "/nonexistent"
    return LiveChannelTrust(
        resolve: { usleep(resolveDelay); return resolveFails ? .failure(.launcherUntrusted) : .success(path) },
        verify: { pid, _ in usleep(verifyDelay); return !verifyFails && LiveChannelLaunch.executablePath(pid) != nil })
}

@MainActor final class Recorder {
    var replies: [LiveReply] = []
    var states: [String] { replies.map(\.state) }
    var last: LiveReply? { replies.last }
}

@MainActor func allReaped(_ seconds: Double = 4) -> Bool {
    spin(seconds) { LiveChannelChild.unreaped.isEmpty }
    return LiveChannelChild.unreaped.isEmpty
}

// MARK: pure wire rules

func wireChecks() {
    check(LiveChannelWire.validBundle("com.apple.TextEdit"), "plain bundle")
    check(LiveChannelWire.validBundle("a-b.c9"), "dash and digits")
    for bad in ["", "-flag", ".hidden", "com.app/evil", "com app", "앱", String(repeating: "a", count: 256), "a\n"] {
        check(!LiveChannelWire.validBundle(bad), "bundle refused: \(bad.debugDescription)")
    }
    check(LiveChannelWire.arguments(bundle: "com.x", pid: 12, windowID: 34, epoch: epochA)
          == ["live", "com.x", "12", "34", epochA], "exact argv")
    check(LiveChannelWire.arguments(bundle: "com.x", pid: 0, windowID: 34, epoch: epochA) == nil, "pid 0")
    check(LiveChannelWire.arguments(bundle: "com.x", pid: -5, windowID: 34, epoch: epochA) == nil, "negative pid")
    check(LiveChannelWire.arguments(bundle: "com.x", pid: 12, windowID: 0, epoch: epochA) == nil, "null window")
    check(LiveChannelWire.arguments(bundle: "com.x", pid: 12, windowID: 3, epoch: epochA.uppercased()) == nil, "upper epoch")
    check(!(LiveChannelWire.arguments(bundle: "com.x", pid: 12, windowID: 3, epoch: epochA) ?? []).contains("--helper"),
          "never --helper")

    var seen = Set<String>()
    for _ in 0..<200 {
        guard let epoch = LiveChannelWire.newEpoch() else { check(false, "epoch"); break }
        check(LiveChannelWire.isLowerHex(epoch, count: 32), "epoch format")
        seen.insert(epoch)
    }
    check(seen.count == 200, "fresh epochs")

    let env = LiveChannelWire.environment(from: ["HOME": "/Users/x", "BW_SESSION": "s", "PATH": "/evil",
                                                 "HAEJO_LIVE_EPOCH": epochA, "DYLD_INSERT_LIBRARIES": "x",
                                                 "PYTHONPATH": "/x", "LANG": "ko_KR.UTF-8"])
    check(env.sorted() == ["HOME=/Users/x", "LANG=ko_KR.UTF-8", "PATH=/usr/bin:/bin:/usr/sbin:/sbin"], "env: \(env)")

    // Requests
    let partial = LiveChannelWire.textFrame(epoch: epochA, type: "partial", text: "금액\n\"x\"")!
    check(partial.last == 0x0A && partial.filter { $0 == 0x0A }.count == 1, "one line per frame")
    let decoded = try? JSONSerialization.jsonObject(with: partial.dropLast()) as? [String: String]
    check(decoded == ["epoch": epochA, "type": "partial", "text": "금액\n\"x\""], "frame round trip")
    check(LiveChannelWire.textFrame(epoch: epochA, type: "confirm", text: "x") == nil, "text frame type")
    check(LiveChannelWire.textFrame(epoch: "nope", type: "final", text: "x") == nil, "frame epoch")
    check(LiveChannelWire.textFrame(epoch: epochA, type: "final", text: String(repeating: "가", count: 1366)) == nil,
          "text bound 4096 bytes")
    let widest = LiveChannelWire.textFrame(epoch: epochA, type: "final", text: String(repeating: "가", count: 1365))
    check(widest != nil && widest!.count <= 16 * 1024, "4095-byte text fits one line")
    let escaped = String(repeating: "\u{1}", count: 4096)  // 4096 bytes, ~24 KB once escaped
    check(LiveChannelWire.textFrame(epoch: epochA, type: "final", text: escaped) == nil, "escaped line bound 16 KiB")
    let edge = LiveChannelWire.textFrame(epoch: epochA, type: "final", text: String(repeating: "\u{1}", count: 2700))
    check(edge == nil || edge!.count <= LiveChannelWire.maxFrameBytes, "no frame over the line bound")

    // A started frame is never replaced or joined by a newer partial/final.
    var box = LiveChannelOutbox()
    let a = Data("AAAAAAAA\n".utf8), b = Data("BB\n".utf8), c = Data("CC\n".utf8), f = Data("FF\n".utf8)
    box.partial(a)
    check(box.next() == a, "first frame")
    box.wrote(3)                       // partial write
    box.partial(b); box.partial(c)     // queued partials coalesce, started one untouched
    check(box.count == 2, "started + one queued partial")
    box.final(f)                       // drops queued partial, never the started remainder
    var sent = Data(a.prefix(3))
    while let bytes = box.next() { sent.append(bytes.prefix(2)); box.wrote(2) }
    check(sent == a + f, "bytes on the wire: \(String(decoding: sent, as: UTF8.self).debugDescription)")
    box.confirm(b); box.clear()
    check(box.next() == nil && box.count == 0, "cleared")
    check(LiveChannelWire.confirmFrame(epoch: epochA, token: "short") == nil, "token format")
    check(LiveChannelWire.confirmFrame(epoch: epochA, token: token) != nil, "confirm frame")

    // Locate reference on text requests: optional, exact 64 lowercase hex, never on confirm.
    let withRef = LiveChannelWire.textFrame(epoch: epochA, type: "final", text: "오른쪽 거", reference: reference1)
    let refObject = withRef.flatMap { try? JSONSerialization.jsonObject(with: $0.dropLast()) as? [String: String] }
    check(refObject == ["epoch": epochA, "type": "final", "text": "오른쪽 거", "reference": reference1], "reference frame")
    let noRef = LiveChannelWire.textFrame(epoch: epochA, type: "partial", text: "x")
    check(noRef.map { !String(decoding: $0, as: UTF8.self).contains("reference") } == true, "absent reference omitted")
    for bad in [String(reference1.dropLast()), reference1 + "0", reference1.uppercased(), "",
                String(reference1.dropLast()) + "\n", String(reference1.dropLast()) + "ｆ",
                String(repeating: "g", count: 64), String(repeating: "a", count: 100_000)] {
        check(LiveChannelWire.textFrame(epoch: epochA, type: "partial", text: "x", reference: bad) == nil,
              "request reference refused: \(bad.prefix(70).debugDescription)")
    }
    check(LiveChannelWire.textFrame(epoch: epochA, type: "confirm", text: "x", reference: reference1) == nil,
          "never a confirm request")

    // Replies
    func parse(_ text: String, epoch: String = epochA) -> Result<LiveReply, LiveChannelFault> {
        LiveChannelWire.parseReply(Data(text.utf8), epoch: epoch)
    }
    func fault(_ text: String) -> LiveChannelFault? {
        if case .failure(let f) = parse(text) { return f }
        return nil
    }
    let full = """
    {"epoch":"\(epochA)","state":"confirm","reason":"ready_to_set","kind":"set_amount","token":"\(token)",\
    "label":"금액","amount":1200,"previous":1000,"row":2,"window_frame":[-100.5,0,800,600],\
    "target_frame":[10,20,120,30],"number":3}
    """
    if case .success(let reply) = parse(full) {
        check(reply == LiveReply(state: "confirm", reason: "ready_to_set", kind: "set_amount", token: token, label: "금액",
                                 amount: 1200, previous: 1000, row: 2,
                                 windowFrame: CGRect(x: -100.5, y: 0, width: 800, height: 600),
                                 targetFrame: CGRect(x: 10, y: 20, width: 120, height: 30), number: 3), "full reply")
    } else { check(false, "full reply parses") }
    check((try? parse("{\"epoch\":\"\(epochA)\",\"state\":\"preview\",\"reason\":\"listening\"}").get()) != nil, "minimal")
    // Production deadlines: entry outlasts 60 s recording + 8 s finalization;
    // result/card stay 30 s; the menu cap ends before Python/helper (170 s).
    let standard = LiveChannelTiming.standard
    check(standard.entry == 70 && standard.result == 30 && standard.card == 30 && standard.total == 165,
          "standard deadlines")
    check(standard.entry >= 60 + 8 && standard.total >= standard.entry + 3 * standard.result
          && standard.total < 170, "deadline budget")

    // Boundaries accepted exactly at the limit, refused one past it.
    func accepts(_ fields: String) -> Bool {
        (try? parse("{\"epoch\":\"\(epochA)\",\"state\":\"preview\",\"reason\":\"ok\",\(fields)}").get()) != nil
    }
    let limits: [(ok: String, bad: String)] = [
        ("\"number\":9999", "\"number\":10000"), ("\"number\":0", "\"number\":-1"),
        ("\"row\":100000", "\"row\":100001"), ("\"row\":1", "\"row\":0"),
        ("\"target_frame\":[-1000000,1000000,100000,100000]", "\"target_frame\":[-1000001,0,10,10]"),
        ("\"window_frame\":[0,0,100000,1]", "\"window_frame\":[0,0,100001,1]"),
        ("\"window_frame\":[0,0,1,1]", "\"window_frame\":[0,0,1,-1]"),
        ("\"label\":\"\(String(repeating: "가", count: 170))aa\"", "\"label\":\"\(String(repeating: "가", count: 171))\""),
    ]
    for (ok, bad) in limits {
        check(accepts(ok), "limit accepted: \(ok.prefix(60))")
        check(!accepts(bad), "past limit refused: \(bad.prefix(60))")
    }
    for scalar in ["\\u2028", "\\u2029", "\\u2066", "\\u2069", "\\u202a", "\\u061c", "\\u200b", "\\u200e", "\\u0007", "\\u0085"] {
        check(!accepts("\"label\":\"a\(scalar)b\""), "label refuses \(scalar)")
    }
    let head = "{\"epoch\":\"\(epochA)\",\"state\":\"preview\",\"reason\":"
    check(parse(head + "\"a_1\(String(repeating: "b", count: 61))\"}").failureValue == nil, "64-char reason")
    for reason in [String(repeating: "a", count: 65), "_lead", "9lead", "a-b", "a b", "ａ", "Ab", ""] {
        check(parse(head + "\"\(reason)\"}").failureValue == .malformedReply,
              "reason refused \(reason.prefix(20).debugDescription)")
    }
    check(!accepts("\"obs_id\":\"x\""), "no obs_id or other runtime field on the UI wire")

    check((try? parse("{\"epoch\":\"\(epochA)\",\"state\":\"preview\",\"reason\":\"ok\"}").get())?.reference == nil,
          "absent reference is nil")
    let located = "{\"epoch\":\"\(epochA)\",\"state\":\"located\",\"reason\":\"found\",\"kind\":\"locate\",\"reference\":\"\(reference1)\"}"
    check((try? parse(located).get())?.reference == reference1, "located/locate carries reference")
    check(LiveReply.failure(.timeout).reference == nil, "old initializer shape still compiles")
    let e = "\"epoch\":\"\(epochA)\""
    let bad: [(String, LiveChannelFault)] = [
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"text\":\"echo\"}", .malformedReply),
        ("{\(e),\"state\":\"done\",\"reason\":\"ok\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"Not Snake\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"token\":\"\(token)\"}", .malformedReply),
        ("{\(e),\"state\":\"confirm\",\"reason\":\"ok\",\"kind\":\"submit\"}", .malformedReply),
        ("{\(e),\"state\":\"confirm\",\"reason\":\"ok\",\"token\":\"\(token)\"}", .malformedReply),
        ("{\(e),\"state\":\"confirm\",\"reason\":\"ok\",\"kind\":\"submit\",\"token\":\"\(token.uppercased())\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"kind\":\"shell\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"amount\":true}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"amount\":1.5}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"amount\":-1}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"amount\":1000000000000}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"amount\":\"12\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"row\":0}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"target_frame\":[1,2,3]}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"target_frame\":[1,2,0,4]}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"target_frame\":[1,2,3,1e300]}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"target_frame\":[1,2,true,4]}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"label\":\"a\\u202eb\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"label\":\"a\\nb\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"label\":7}", .malformedReply),
        ("{\"epoch\":\"\(String(repeating: "c", count: 32))\",\"state\":\"preview\",\"reason\":\"ok\"}", .staleReply),
        ("{\"epoch\":\"x\",\"state\":\"preview\",\"reason\":\"ok\"}", .malformedReply),
        ("{\"state\":\"preview\",\"reason\":\"ok\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"amount\":NaN}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"target_frame\":[1,2,3,Infinity]}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"target_frame\":[1,2,3,1e400]}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"amount\":1e3}", .malformedReply),
        ("{\"epoch\":\"\(epochA.uppercased())\",\"state\":\"preview\",\"reason\":\"ok\"}", .malformedReply),
        ("{\"epoch\":\"\(epochA)\",\"state\":\"preview\",\"reason\":\"ok\",\"live_epoch\":\"\(epochA)\"}", .malformedReply),
        // reference: only on located/locate, exact 64 lowercase hex string.
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"reference\":\"\(reference1)\"}", .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"flow\",\"reference\":\"\(reference1)\"}", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":\"\(reference1)\"}", .malformedReply),
        ("{\(e),\"state\":\"confirm\",\"reason\":\"ok\",\"kind\":\"locate\",\"token\":\"\(token)\",\"reference\":\"\(reference1)\"}",
         .malformedReply),
        ("{\(e),\"state\":\"verified\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":\"\(reference1)\"}", .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":null}", .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":7}", .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":true}", .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":[\"\(reference1)\"]}", .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":\"\(reference1.uppercased())\"}",
         .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":\"\(reference1)0\"}", .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":\"\(reference1.dropLast())\\n\"}",
         .malformedReply),
        ("{\(e),\"state\":\"located\",\"reason\":\"ok\",\"kind\":\"locate\",\"reference\":\"\(String(repeating: "a", count: 9000))\"}",
         .malformedReply),
        ("[1]", .malformedReply), ("not json", .malformedReply), ("", .malformedReply),
        ("{\(e),\"state\":\"preview\",\"reason\":\"ok\",\"label\":\"\(String(repeating: "x", count: 20000))\"}", .replyTooLarge),
    ]
    for (text, expected) in bad { check(fault(text) == expected, "reply refused \(expected): \(text.prefix(90))") }

    // Agent review: exactly {epoch, state:"review", reason:"agent_review"}; nothing else rides along.
    let review = "{\(e),\"state\":\"review\",\"reason\":\"agent_review\"}"
    if case .success(let reply) = parse(review) {
        check(reply == LiveReply(state: "review", reason: "agent_review", kind: nil, token: nil, label: nil, amount: nil,
                                 previous: nil, row: nil, windowFrame: nil, targetFrame: nil, number: nil),
              "review parses to a bare reply")
    } else { check(false, "review parses") }
    check(LiveChannelWire.reviewKeys == ["epoch", "state", "reason"] && LiveChannelWire.reviewReason == "agent_review",
          "review shape constants")
    let junkReview: [String] = [
        "{\(e),\"state\":\"review\",\"reason\":\"ok\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_reviewed\"}",
        "{\(e),\"state\":\"review\"}",
        "{\(e),\"state\":\"review\",\"reason\":null}",
        "{\(e),\"state\":\"review\",\"reason\":7}",
        "{\(e),\"state\":\"Review\",\"reason\":\"agent_review\"}",
        "{\(e),\"state\":\"preview\",\"reason\":\"agent_review\"}",
        "{\(e),\"state\":\"held\",\"reason\":\"agent_review\"}",
        "{\(e),\"state\":\"error\",\"reason\":\"agent_review\"}",
        "{\(e),\"state\":\"confirm\",\"reason\":\"agent_review\",\"kind\":\"submit\",\"token\":\"\(token)\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"kind\":\"submit\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"kind\":\"survey\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"token\":\"\(token)\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"label\":\"x\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"text\":\"echo\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"draft\":\"x\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"number\":1}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"amount\":1}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"window_frame\":[0,0,10,10]}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"target_frame\":[0,0,10,10]}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"reference\":\"\(reference1)\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"direction\":\"up\"}",
        "{\(e),\"state\":\"review\",\"reason\":\"agent_review\",\"counts\":{}}",
        "{\"state\":\"review\",\"reason\":\"agent_review\"}",
        "[{\(e),\"state\":\"review\",\"reason\":\"agent_review\"}]",
    ]
    for text in junkReview { check(fault(text) == .malformedReply, "junk review refused: \(text.prefix(110))") }
    check(fault("{\"epoch\":\"\(String(repeating: "c", count: 32))\",\"state\":\"review\",\"reason\":\"agent_review\"}")
          == .staleReply, "stale review refused")
    check(fault(String(decoding: [0x7B, 0xFF, 0x7D], as: UTF8.self)) == .malformedReply, "invalid utf8")
    check(LiveChannelWire.parseReply(Data([0x7B, 0xFF, 0x7D]), epoch: epochA).failureValue == .malformedReply, "raw bytes")
}

extension Result {
    var failureValue: Failure? { if case .failure(let f) = self { return f }; return nil }
}

// MARK: lifecycle with fake children

@MainActor func happyPath() {
    setenv("HAEJO_SECRET_PROBE", "secret-value", 1)
    setenv("BW_SESSION", "probe", 1)
    let channel = LiveChannel(testingTrust: trust("happy"), timing: fast)
    let log = Recorder()
    var pressed = false
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { reply in
        log.replies.append(reply)
        if reply.state == "confirm", let t = reply.token, !pressed {
            pressed = true
            channel.confirm(token: String(repeating: "0", count: 32))  // not the card: ignored
            channel.confirm(token: t)
            channel.confirm(token: t)                                   // consumed: ignored
        }
    }
    for i in 0..<200 { channel.partial("금액 \(i)") }  // queued before launch, coalesced
    spin(8) { !log.replies.isEmpty }
    check(log.states.first == "preview", "first preview \(log.states)")
    check(log.replies.first?.number == 1, "200 queued partials coalesced to one: \(String(describing: log.replies.first?.number))")
    check(log.replies.first?.targetFrame == CGRect(x: 10, y: 20, width: 30, height: 40), "frame passed through")
    for i in 0..<50 { channel.partial("금액 \(i)") }
    channel.final("금액 1200")  // must not be lost behind partials
    channel.partial("ignored after final")
    spin(8) { log.states.contains("dispatched") || log.states.contains("error") }
    spin(0.2)
    let tail = log.replies.filter { $0.state != "preview" }
    // dispatched is decisive: the fake's later "verified" is hidden.
    check(tail.map(\.state) == ["confirm", "dispatched"], "sequence \(log.states) \(log.replies.map(\.reason))")
    check(tail.first?.label == "금액" && tail.first?.amount == 1200 && tail.first?.previous == 1000 && tail.first?.row == 2,
          "card fields")
    check(tail.last?.number == 1, "exactly one confirm delivered")
    check(log.replies.allSatisfy { $0.state != "error" }, "fake saw exact argv/env/fds: \(log.replies.map(\.reason))")
    check(channel.testingEpoch == nil, "directive ended after dispatched")
    check(allReaped(), "happy child reaped")
    unsetenv("HAEJO_SECRET_PROBE"); unsetenv("BW_SESSION")
}

@MainActor func expectFailure(_ script: String, _ expected: LiveChannelFault, final text: String? = "금액 1",
                              trustValue: LiveChannelTrust? = nil, press: Bool = false, line: Int = #line,
                              after: ((LiveChannel, Recorder) -> Void)? = nil) {
    let channel = LiveChannel(testingTrust: trustValue ?? trust(script), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { reply in
        log.replies.append(reply)
        if press, reply.state == "confirm", let t = reply.token { channel.confirm(token: t) }
    }
    if let text { channel.final(text) }
    spin(13) { log.states.contains("error") }
    check(log.last?.state == "error" && log.last?.reason == expected.rawValue,
          "\(script): expected \(expected.rawValue), got \(log.replies.map { "\($0.state)/\($0.reason)" })", line: line)
    check(log.states.filter { $0 == "error" }.count == 1, "\(script): one error", line: line)
    after?(channel, log)
    let count = log.replies.count
    spin(0.3)
    check(log.replies.count == count, "\(script): nothing after the end", line: line)
    check(allReaped(), "\(script): child reaped", line: line)
}

@MainActor func failures_() {
    expectFailure("malformed", .malformedReply)
    expectFailure("stale", .staleReply)
    expectFailure("oversize", .replyTooLarge)
    expectFailure("eof", .channelClosed)
    expectFailure("early_card", .unexpectedReply, final: nil)
    expectFailure("early_verified", .unexpectedReply)
    expectFailure("two_cards", .unexpectedReply)
    expectFailure("silent", .timeout)  // reads, never answers the final
    expectFailure("chatty", .expired, final: nil)  // no final within entry
    expectFailure("card_wait", .expired) { channel, _ in channel.confirm(token: token) }  // card not pressed in time
    expectFailure("flood", .tooManyReplies, final: nil)
    expectFailure("card_preview", .unexpectedReply)               // nothing may replace a shown card
    expectFailure("press_preview", .unexpectedReply, press: true)  // stale preview after the press
    expectFailure("press_eof", .channelClosed, press: true)        // drop after press: controller shows uncertainty
    // Agent review only right after the final, before any card.
    expectFailure("early_review", .unexpectedReply, final: nil)    // review before any final
    expectFailure("card_review", .unexpectedReply)                 // a review may not replace a shown card
    expectFailure("press_review", .unexpectedReply, press: true)   // nor follow a press

    // Untrusted: never spawned, no data.
    expectFailure("marker_start", .launcherUntrusted, trustValue: trust("marker_start", resolveFails: true))
    check(!marker("marker_start"), "unresolved launcher never ran")
    expectFailure("marker_start", .launcherUntrusted, trustValue: trust("marker_start", verifyFails: true))
    check(!marker("marker_data"), "unverified child received no bytes")

    // Invalid target: no launch at all.
    for (bundle, pid, window) in [("-evil", pid_t(5), CGWindowID(1)), ("com.x", pid_t(0), CGWindowID(1)),
                                  ("com.x", getpid(), CGWindowID(1)), ("com.x", pid_t(5), CGWindowID(0))] {
        let channel = LiveChannel(testingTrust: trust("marker_invalid"), timing: fast)
        let log = Recorder()
        channel.begin(bundle: bundle, pid: pid, windowID: window) { log.replies.append($0) }
        spin(1) { !log.replies.isEmpty }
        check(log.replies.map(\.reason) == ["invalid_target"], "invalid target \(bundle) \(pid) \(window)")
    }
    check(!marker("marker_invalid"), "invalid target never ran")
}

/// The fake reports in `number` what reference each text request carried:
/// 0 absent, 1 reference1, 2 anything else (or an unexpected key).
@MainActor func referenceFlow() {
    let channel = LiveChannel(testingTrust: trust("ref_echo"), timing: fast)
    func run(_ prepare: () -> Void) -> [LiveReply] {
        let log = Recorder()
        channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
        prepare()
        channel.partial("오른쪽")
        spin(8) { !log.replies.isEmpty }
        channel.final("아니, 오른쪽 거")
        spin(8) { log.states.contains("located") || log.states.contains("error") }
        return log.replies
    }
    let carried = run { channel.setLocateReference(reference1) }
    check(carried.map(\.number) == [1, 1], "partial and final carry the reference: \(carried.map(\.number))")
    check(carried.last?.state == "located" && carried.last?.reference == reference2, "located returns a new digest")
    check(run {}.map(\.number) == [0, 0], "no reference crosses directives")
    check(run { channel.setLocateReference("ABC") }.map(\.number) == [0, 0], "malformed reference attaches nothing")
    check(run { channel.setLocateReference(reference1); channel.setLocateReference(nil) }.map(\.number) == [0, 0],
          "nil clears")
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { _ in }
    channel.setLocateReference(reference1)
    channel.cancel()
    channel.setLocateReference(reference1)  // no directive: ignored
    check(run {}.map(\.number) == [0, 0], "cancelled reference never reaches the next directive")
    check(allReaped(), "reference children reaped")
}

/// Cancelled while the launcher is resolved or verified: no reply, and no
/// launcher left running for the dead directive.
@MainActor func cancelDuringLaunch() {
    let slowResolve = LiveChannel(testingTrust: trust("slow_resolve", resolveDelay: 300_000, verifyDelay: 800_000), timing: fast)
    let log = Recorder()
    slowResolve.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    slowResolve.cancel()
    let slowVerify = LiveChannel(testingTrust: trust("slow_verify", verifyDelay: 300_000), timing: fast)
    slowVerify.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    spin(8) { marker("slow_verify") }  // spawned, verification still sleeping
    slowVerify.cancel()
    spin(0.8)
    check(log.replies.isEmpty, "cancelled launches stay silent: \(log.states)")
    check(!marker("slow_resolve"), "never spawned after cancel during resolve")
    let pid = (try? String(contentsOfFile: markers + "/slow_verify", encoding: .utf8)).flatMap { pid_t($0) } ?? 0
    check(pid > 0 && kill(pid, 0) == -1 && errno == ESRCH, "child cancelled during verify was killed and reaped")
    check(LiveChannelChild.unreaped.isEmpty, "nothing left unreaped")
}

@MainActor func secondFinal() {
    let channel = LiveChannel(testingTrust: trust("chatty"), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    channel.final("하나")
    channel.final("둘")
    spin(1) { log.states.contains("error") }
    check(log.replies.map(\.reason) == ["second_final"], "second final \(log.replies.map(\.reason))")
    check(allReaped(), "second final child reaped")
}

@MainActor func lateMessagesHidden() {
    let channel = LiveChannel(testingTrust: trust("late"), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    channel.final("위치")
    spin(8) { !log.replies.isEmpty }
    spin(0.8)
    check(log.states == ["located"], "only the decisive reply: \(log.states)")
    check(allReaped(), "late child reaped")
}

/// A review after the final is terminal: one bare reply, no confirm frame ever
/// written, every later line (card, preview, error) hidden, child reaped.
@MainActor func reviewTerminal() {
    let channel = LiveChannel(testingTrust: trust("review"), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { reply in
        log.replies.append(reply)
        if let t = reply.token { channel.confirm(token: t) }  // no card may appear; if one did, pressing is caught below
    }
    channel.partial("저번에 하던 거")
    spin(3) { !log.replies.isEmpty }
    channel.final("저번에 하던 거 이어서 해 줘")
    spin(3) { log.states.contains("review") || log.states.contains("error") }
    spin(0.8)
    check(log.states == ["preview", "review"], "review is terminal: \(log.states) \(log.replies.map(\.reason))")
    check(log.last?.reason == "agent_review" && log.last?.kind == nil && log.last?.token == nil
          && log.last?.label == nil && log.last?.number == nil, "review carries nothing")
    check(channel.testingEpoch == nil, "directive ended after review")
    channel.confirm(token: token)  // no directive: ignored
    check(!marker("review_confirm"), "no confirm frame ever reached the child")
    check(allReaped(), "review child reaped")
}

@MainActor func hungChildAndBackpressure() {
    let channel = LiveChannel(testingTrust: trust("hung"), timing: fast)
    let log = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { log.replies.append($0) }
    spin(8) { channel.testingChildPID != nil }
    check(channel.testingChildPID != nil, "hung child launched")
    let big = String(repeating: "가", count: 1300)  // ~3.9 KB per frame
    let started = Date()
    for _ in 0..<400 { channel.partial(big) }  // ~1.5 MB against a 64 KB pipe nobody reads
    check(Date().timeIntervalSince(started) < 1.0, "partials never block the main actor")
    check(channel.testingOutboxCount <= 2, "outbox bounded by coalescing: \(channel.testingOutboxCount)")
    var ticks = 0
    var nextTick = Date()
    spin(8) {
        if Date() >= nextTick { ticks += 1; nextTick = Date().addingTimeInterval(0.05) }
        return log.states.contains("error")
    }
    check(ticks >= 5, "main loop stayed responsive: \(ticks)")
    check(log.replies.map(\.reason) == ["expired"], "hung expiry \(log.replies.map(\.reason))")
    check(allReaped(), "SIGTERM-ignoring child killed and reaped")
}

@MainActor func restartAndCancel() {
    let channel = LiveChannel(testingTrust: trust("chatty"), timing: fast)
    let first = Recorder(), second = Recorder()
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { first.replies.append($0) }
    let epoch1 = channel.testingEpoch
    spin(8) { !first.replies.isEmpty }
    check(!first.replies.isEmpty, "first directive running")
    let pid1 = channel.testingChildPID
    channel.begin(bundle: "com.example.app", pid: 4242, windowID: 77) { second.replies.append($0) }
    let epoch2 = channel.testingEpoch
    check(epoch1 != nil && epoch2 != nil && epoch1 != epoch2, "fresh epoch per begin")
    let frozen = first.replies.count
    spin(8) { second.replies.count >= 3 }
    check(first.replies.count == frozen, "old directive silent after restart")
    check(second.replies.count >= 3, "new directive live")
    if let pid1 { check(LiveChannelChild.unreaped[pid1] == nil, "old child ended") }
    let before = second.replies.count
    channel.cancel()
    spin(0.5)
    check(second.replies.count == before, "cancel sends nothing back")
    check(channel.testingEpoch == nil, "cancel clears directive")
    channel.partial("x"); channel.final("y"); channel.confirm(token: token)  // all ignored, no crash
    check(allReaped(), "restart/cancel children reaped")
}

wireChecks()
MainActor.assumeIsolated {
    happyPath()
    failures_()
    cancelDuringLaunch()
    referenceFlow()
    secondFinal()
    lateMessagesHidden()
    reviewTerminal()
    hungChildAndBackpressure()
    restartAndCancel()
}
if failures == 0 { print("live-channel-pass") } else { print("failures: \(failures)"); exit(1) }
