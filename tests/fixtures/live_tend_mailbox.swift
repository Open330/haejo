import Foundation

// Headless check client for setup/LiveTendMailbox.swift. Talks only to the
// temporary fake socket path it is given; prints one delivery line. Modes
// starting "preview" check preview(pane:socket:), "answer" answer(for:dispatchID:),
// "wait" waitAnswer(for:dispatchID:).
// Usage: check <socket> <mode> <step ms> <call ms>

final class Calls: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0
    func next() -> Int { lock.lock(); defer { lock.unlock() }; count += 1; return count }
}

func describe(_ delivery: LiveAgentDelivery) -> String {
    switch delivery {
    case .queued(let id): return "queued:" + id
    case .unavailable: return "unavailable"
    case .changed: return "changed"
    case .uncertain: return "uncertain"
    }
}

func run(_ path: String, _ mode: String, _ step: Int, _ total: Int) async -> String {
    let text = "README 오타를 고쳐 주세요.\n두 번째 줄: \"인용\" \\ 끝 </script> \u{00e9}"
    let destination = LiveAgentDestination(
        pane: ["bad-pane", "answer-bad-pane", "wait-bad-pane"].contains(mode) ? "42" : "%42",
        agentSessionID: ["bad-session", "answer-bad-session", "wait-bad-session"].contains(mode) ? "not-a-uuid"
            : "0b6f7a52-1c2d-4e5f-8a9b-0c1d2e3f4a5b",
        kind: ["bad-kind", "answer-bad-kind", "wait-bad-kind"].contains(mode) ? "shell" : "codex",
        project: "/Users/someone/work/haejo", session: "work", socket: "default")
    let request = LiveAgentRequest(
        destination: destination,
        text: mode == "stop-word" ? "멈춰" : mode == "untrimmed" ? text + " " : text,
        execute: mode == "execute",
        dispatchID: UUID(uuidString: "7D444840-9DC0-11D1-B245-5FFDCE74FAD2")!)
    let calls = Calls()
    let available: @Sendable () -> Bool = {
        switch mode {
        case "locked": return false
        case "lock-late": return calls.next() == 1
        default: return true
        }
    }
    let mailbox = LiveTendMailbox(path: path, available: available, stepMilliseconds: step, callMilliseconds: total)
    let _: any Sendable = LiveTendMailbox()

    if mode.hasPrefix("preview") {
        let pane = mode == "preview-bad-pane" ? "42" : mode == "preview-long-pane" ? "%1234567890" : "%42"
        let socket = mode == "preview-empty-socket" ? "" : mode == "preview-bad-socket" ? "def\nault"
            : mode == "preview-long-socket" ? String(repeating: "s", count: 4097) : "default"
        let mailbox = LiveTendMailbox(path: path, available: { mode != "preview-locked" },
                                      stepMilliseconds: step, callMilliseconds: total)
        let started = DispatchTime.now().uptimeNanoseconds
        let found = await Task.detached { () -> LiveAgentDestination? in
            if mode == "preview-cancel" { withUnsafeCurrentTask { $0?.cancel() } }
            return await mailbox.preview(pane: pane, socket: socket)
        }.value
        let elapsed = (DispatchTime.now().uptimeNanoseconds - started) / 1_000_000
        let shown = found.map { ["preview", $0.pane, $0.agentSessionID, $0.kind, $0.project, $0.session, $0.socket]
            .joined(separator: "|") } ?? "none"
        return "delivery=\(shown) elapsed=\(elapsed)"
    }

    if mode.hasPrefix("answer") {
        // The answer is printed as state:base64(body) so newlines and Korean survive one output line.
        let mailbox = LiveTendMailbox(path: path, available: { mode != "answer-locked" },
                                      stepMilliseconds: step, callMilliseconds: total)
        let started = DispatchTime.now().uptimeNanoseconds
        let found = await Task.detached { () -> (state: String, body: String)? in
            if mode == "answer-cancel" { withUnsafeCurrentTask { $0?.cancel() } }
            return await mailbox.answer(for: destination, dispatchID: request.dispatchID)
        }.value
        let elapsed = (DispatchTime.now().uptimeNanoseconds - started) / 1_000_000
        let shown = found.map { "answer:" + $0.state + ":" + Data($0.body.utf8).base64EncodedString() } ?? "none"
        return "delivery=\(shown) elapsed=\(elapsed)"
    }

    if mode.hasPrefix("wait") {
        // Same output as the answer modes; waitAnswer holds one collaboration_wait line.
        let mailbox = LiveTendMailbox(path: path, available: { mode != "wait-locked" },
                                      stepMilliseconds: step, callMilliseconds: total)
        let started = DispatchTime.now().uptimeNanoseconds
        let task = Task.detached { () -> (state: String, body: String)? in
            if mode == "wait-cancel" { withUnsafeCurrentTask { $0?.cancel() } }
            return await mailbox.waitAnswer(for: destination, dispatchID: request.dispatchID)
        }
        if mode == "wait-cancel-during" {
            try? await Task.sleep(nanoseconds: 300_000_000)
            task.cancel()
        }
        let found = await task.value
        let elapsed = (DispatchTime.now().uptimeNanoseconds - started) / 1_000_000
        let shown = found.map { "answer:" + $0.state + ":" + Data($0.body.utf8).base64EncodedString() } ?? "none"
        return "delivery=\(shown) elapsed=\(elapsed)"
    }

    let started = DispatchTime.now().uptimeNanoseconds
    let task = Task.detached { () -> LiveAgentDelivery in
        if mode == "cancel-early" { withUnsafeCurrentTask { $0?.cancel() } }
        return await mailbox.send(request)
    }
    if mode == "cancel-during" {
        try? await Task.sleep(nanoseconds: 150_000_000)
        task.cancel()
    }
    let delivery = await task.value
    let elapsed = (DispatchTime.now().uptimeNanoseconds - started) / 1_000_000
    return "delivery=\(describe(delivery)) elapsed=\(elapsed)"
}

let arguments = CommandLine.arguments
guard arguments.count == 5, let step = Int(arguments[3]), let total = Int(arguments[4]) else { exit(64) }
print(await run(arguments[1], arguments[2], step, total))
