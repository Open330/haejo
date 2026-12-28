// Headless checks for LiveAgentSession.lastQueued: kept only for Tend's exact receipt of the
// request's own dispatch id, and cleared by every later change. Built by
// tests/test_live_agent_receipt.py with the real setup/LiveAgentSession.swift and the support
// declarations of tests/test_live_agent_session.py. No window, microphone, process, Tend or network.
import Foundation

nonisolated(unsafe) var failures = 0  // main-actor fixture
@MainActor func check(_ condition: @autoclosure () -> Bool, _ name: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(name)") }
}

func bail(_ message: String, line: Int = #line) -> Never {
    print("FAIL line \(line): \(message)")
    exit(1)
}

// A failed expectation must never hang the run: the test harness times out at 120 s.
Thread.detachNewThread {
    Thread.sleep(forTimeInterval: 110)
    print("FAIL: fixture did not finish within 110 s")
    exit(2)
}

@MainActor final class FakeSpeech: LiveSpeechDriving {
    var receive: ((LiveSpeechEvent) -> Void)?
    func start(_ receive: @escaping (LiveSpeechEvent) -> Void) { self.receive = receive }
    func finish() {}
    func cancel() {}
}

final class FakeTransport: LiveAgentTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var fetches: [CheckedContinuation<[LiveAgentDestination], Error>] = []
    private var sends: [(LiveAgentRequest, CheckedContinuation<LiveAgentDelivery, Never>)] = []
    private var requests: [LiveAgentRequest] = []

    var sent: [LiveAgentRequest] { lock.withLock { requests } }
    var pendingFetches: Int { lock.withLock { fetches.count } }

    func destinations() async throws -> [LiveAgentDestination] {
        try await withCheckedThrowingContinuation { c in lock.withLock { fetches.append(c) } }
    }
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {
        await withCheckedContinuation { c in lock.withLock { requests.append(request); sends.append((request, c)) } }
    }
    func answerFetch(_ list: [LiveAgentDestination], line: Int = #line) {
        let c: CheckedContinuation<[LiveAgentDestination], Error>? =
            lock.withLock { fetches.isEmpty ? nil : fetches.removeFirst() }
        guard let c else { bail("no pending fetch", line: line) }
        c.resume(returning: list)
    }
    /// Answers the oldest send with a delivery made from that very request.
    func answerSend(_ make: (LiveAgentRequest) -> LiveAgentDelivery, line: Int = #line) {
        let next: (LiveAgentRequest, CheckedContinuation<LiveAgentDelivery, Never>)? =
            lock.withLock { sends.isEmpty ? nil : sends.removeFirst() }
        guard let next else { bail("no pending send", line: line) }
        next.1.resume(returning: make(next.0))
    }
}

func yieldAgentLoop(_ ms: Int = 40) async { try? await Task.sleep(for: .milliseconds(ms)) }
func waitArmed() async { await yieldAgentLoop(700) }
/// For a draft that must arm: the real timer's end, however busy the machine is (5 s at most).
@MainActor func waitArmed(_ session: LiveAgentSession) async {
    await waitArmed()
    for _ in 0..<500 where session.approvalID == nil { await yieldAgentLoop(10) }
}

let codex = LiveAgentDestination(pane: "%31", agentSessionID: "s1", kind: "codex",
                                 project: "/Users/example/haejo", session: "work", socket: "/tmp/tmux-501/default")
let claude = LiveAgentDestination(pane: "%7", agentSessionID: "s2", kind: "claude_code",
                                  project: "/Users/example/other", session: "main", socket: "/tmp/tmux-501/default")

func exact(_ request: LiveAgentRequest) -> LiveAgentDelivery {
    .queued("dispatch-" + request.dispatchID.uuidString.lowercased())
}

let speech = FakeSpeech()
let transport = FakeTransport()
let session = LiveAgentSession(speech: speech, transport: transport, available: { true })

@MainActor func start() async {
    session.open(draft: "")
    check(session.lastQueued == nil, "nothing queued on open")
    await yieldAgentLoop()
    transport.answerFetch([codex, claude])
    await yieldAgentLoop()
    session.select(codex)
}

@MainActor func queued(_ request: LiveAgentRequest?, _ to: LiveAgentDestination = codex) -> Bool {
    guard let request, let last = session.lastQueued else { return false }
    return last.destination == to && last.dispatchID == request.dispatchID
}

/// Edits, waits for approval, sends once and answers with `make`; returns the request sent.
@MainActor func send(_ text: String, _ make: (LiveAgentRequest) -> LiveAgentDelivery,
                     line: Int = #line) async -> LiveAgentRequest? {
    session.edit(text)
    await waitArmed(session)
    guard let id = session.approvalID else { check(false, "armed \(text): \(session.status)", line: line); return nil }
    let before = transport.sent.count
    session.confirm(approvalID: id)
    check(session.lastQueued == nil, "a new send clears the receipt", line: line)
    await yieldAgentLoop()
    check(transport.sent.count == before + 1, "sent once: \(text)", line: line)
    let request = transport.sent.last
    transport.answerSend(make, line: line)
    await yieldAgentLoop()
    return request
}

/// Sends `text`, answers with its exact receipt and checks that it is kept for `to`.
@MainActor func keep(_ text: String, _ to: LiveAgentDestination = codex, line: Int = #line) async {
    let request = await send(text, exact, line: line)
    check(queued(request, to), "exact receipt kept: \(text)", line: line)
}

// 1. Exact receipt: kept with the request's own agent and dispatch id; wording stays modest.
await start()
let first = await send("이 페이지를 요약해 줘", exact)
check(queued(first), "exact receipt kept")
check(session.status.contains("전달했어요") && session.status.contains("‘답변 확인’"), "answer hint: \(session.status)")
check(!session.status.contains("완료") && !session.status.contains("받았") && !session.status.contains("답했"),
      "queued is not success: \(session.status)")
check(!session.status.contains("이 페이지"), "no draft text in the status")
if let first {
    let short = String(first.dispatchID.uuidString.lowercased().prefix(8))
    check(session.status.contains("접수 \(short)") && !session.status.contains("dispatch") && !session.status.contains("…"),
          "exact receipt named by its own id: \(session.status)")
    check(!session.status.contains("아직 실행이나"), "compact queued notice: \(session.status)")
}

// 2. Any other receipt is shown as given but never kept and never offers an answer check.
let ids: [(LiveAgentRequest) -> LiveAgentDelivery] = [
    { _ in .queued("req-1") }, { _ in .queued("q") }, { _ in .queued("") },
    { .queued("dispatch-" + $0.dispatchID.uuidString) },
    { .queued($0.dispatchID.uuidString.lowercased()) },
    { .queued("dispatch-" + $0.dispatchID.uuidString.lowercased() + " ") },
    { .queued(" dispatch-" + $0.dispatchID.uuidString.lowercased()) },
    { .queued("Dispatch-" + $0.dispatchID.uuidString.lowercased()) },
    { _ in .queued("dispatch-" + UUID().uuidString.lowercased()) },
]
for (index, make) in ids.enumerated() {
    let request = await send("다른 접수 \(index)", make)
    check(request != nil && session.lastQueued == nil, "receipt \(index) not kept")
    check(session.status.contains("전달했어요") && !session.status.contains("답변 확인"),
          "receipt \(index) wording: \(session.status)")
}

// 3. Stop, uncertain, unavailable, close and open all clear it.
await keep("하나")
session.stop()
check(session.lastQueued == nil, "stop clears")
await keep("둘")
_ = await send("셋", { _ in .uncertain })
check(session.lastQueued == nil && !session.status.contains("답변 확인"), "uncertain clears")
await keep("넷")
_ = await send("다섯", { _ in .unavailable })
check(session.lastQueued == nil, "unavailable clears")
await keep("여섯")
session.close()
check(session.lastQueued == nil, "close clears")
await start()
check(session.lastQueued == nil, "a new open starts empty")

// 4. A new draft (typed or dictated), a mode change or another agent clears it; the same pick does not.
await keep("일곱")
session.select(codex)
check(queued(transport.sent.last), "the same pick keeps it")
session.edit("새 초안")
check(session.lastQueued == nil, "typing clears")
await keep("여덟")
session.pressBegan()
speech.receive?(.listening)
session.pressEnded()
speech.receive?(.final("취소"))
check(queued(transport.sent.last), "a spoken stop adds no draft and keeps it")
session.pressBegan()
speech.receive?(.listening)
session.pressEnded()
speech.receive?(.final("테스트를 돌려 줘"))
check(session.draft == "테스트를 돌려 줘" && session.lastQueued == nil, "dictated draft clears")
await keep("아홉")
session.setExecute(true)
check(session.lastQueued == nil, "mode change clears")
session.setExecute(false)
await keep("열")
session.select(claude)
check(session.lastQueued == nil, "another agent clears")
await keep("열하나", claude)
session.close()

if failures > 0 { print("live-agent-receipt-fail \(failures)"); exit(1) }
print("live-agent-receipt-pass")
exit(0)
