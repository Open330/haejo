// Headless checks for setup/LiveTend.swift, compiled together with it. The
// shared Live agent types below mirror setup/LiveAgentSession.swift's contract,
// and LiveTendMailbox is an inert stand-in (its real checks live in
// tests/test_live_tend_mailbox.py). Unit checks inject a fake runner for
// `tend mcp` and a fake mailbox for previews and sends: no process, no Tend,
// no socket. When a folder is passed as argv[1], a second part drives the real
// process runner against offline mock scripts the Python test wrote there.
import Foundation

struct LiveAgentDestination: Equatable, Sendable {
    let pane: String
    let agentSessionID: String
    let kind: String
    let project: String
    let session: String
    let socket: String
}

struct LiveAgentRequest: Equatable, Sendable {
    let destination: LiveAgentDestination
    let text: String
    let execute: Bool
    let dispatchID: UUID
}

enum LiveAgentDelivery: Equatable, Sendable { case queued(String), unavailable, changed, uncertain }

protocol LiveAgentTransport: Sendable {
    func destinations() async throws -> [LiveAgentDestination]
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery
}

struct LiveAgentScan: Equatable, Sendable {
    enum Progress: Equatable, Sendable { case scanning, complete, partial }
    let destinations: [LiveAgentDestination]
    let progress: Progress
}

protocol LiveAgentProgressiveTransport: LiveAgentTransport {
    func scan(_ update: @escaping @Sendable (LiveAgentScan) async -> Void) async throws -> LiveAgentScan
}

/// Stand-in for the real mailbox; only its default construction is exercised.
struct LiveTendMailbox: Sendable {
    static let reached = Counter()
    func preview(pane: String, socket: String) async -> LiveAgentDestination? { Self.reached.bump(); return nil }
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery { Self.reached.bump(); return .unavailable }
}

// MARK: - Helpers

final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var value = 0
    func bump() { lock.withLock { value += 1 } }
    var count: Int { lock.withLock { value } }
}

@MainActor final class Report {
    var failures: [String] = []
    func check(_ ok: Bool, _ name: String, line: Int = #line) {
        if !ok { failures.append("FAIL \(name) (line \(line))") }
    }
}

typealias Server = @Sendable ([String: Any]) -> [String]

func json(_ object: Any) -> String {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data()
    return String(decoding: data, as: UTF8.self)
}

func reply(_ id: Any, _ result: Any) -> String { json(["jsonrpc": "2.0", "id": id, "result": result] as [String: Any]) }

func textResult(_ text: String, isError: Bool? = nil) -> [String: Any] {
    var result: [String: Any] = ["content": [["type": "text", "text": text]]]
    if let isError { result["isError"] = isError }
    return result
}

func arguments(_ message: [String: Any]) -> [String: Any] {
    ((message["params"] as? [String: Any])?["arguments"] as? [String: Any]) ?? [:]
}

func toolName(_ message: [String: Any]) -> String? { (message["params"] as? [String: Any])?["name"] as? String }

func isBool(_ value: Any?, _ expected: Bool) -> Bool {
    guard let n = value as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID() else { return false }
    return n.boolValue == expected
}

/// A JSON-RPC tend answering initialize and tend_status only.
func tend(status: String = "{\"agents\":[]}", name: String = "tend", statusError: Bool = false) -> Server {
    return { message in
        switch message["method"] as? String {
        case "initialize":
            return [reply(1, ["protocolVersion": "2024-11-05", "capabilities": [String: Any](),
                              "serverInfo": ["name": name, "version": "0.10.82"]] as [String: Any])]
        case "tools/call" where toolName(message) == "tend_status":
            return [reply(2, textResult(status, isError: statusError ? true : nil))]
        default:
            return []
        }
    }
}

func agent(_ pane: String, kind: String = "codex", state: String = "idle", session: String = "work",
           cwd: String = "/Users/example/haejo", socket: String = "default") -> [String: String] {
    ["kind": kind, "pane": pane, "socket": socket, "session": session, "cwd": cwd, "state": state]
}

func status(_ agents: [[String: Any]]) -> String { json(["agents": agents]) }

func destination(_ pane: String, kind: String = "codex", id: String = "0b0e7c1e-5b2a-4c1d-9f00-123456789abc",
                 session: String = "work",
                 project: String = "/Users/example/haejo", socket: String = "default") -> LiveAgentDestination {
    LiveAgentDestination(pane: pane, agentSessionID: id, kind: kind, project: project, session: session, socket: socket)
}

/// A distinct session UUID per pane number.
func uuid(_ n: Int) -> String { String(format: "00000000-0000-4000-8000-%012ld", n) }

/// Fake `tend mcp`: runs `server` as a JSON-RPC peer. Anything but `["mcp"]`
/// is recorded and refused.
final class FakeTend: LiveTendRunning, @unchecked Sendable {
    private let lock = NSLock()
    var server: Server = tend()
    var launches = true
    var argv: [[String]] = []
    var writes: [Data] = []
    var messages: [[String: Any]] = []
    var timeouts: [TimeInterval] = []
    /// Runs inside each launch, e.g. to advance a fake clock.
    var elapse: (@Sendable () -> Void)?

    func run(_ executable: URL, _ arguments: [String], first: Data?, timeout: TimeInterval,
             next: (@Sendable (Data) -> LiveTendStep)?) async -> LiveTendRun {
        lock.withLock {
            timeouts.append(timeout)
            elapse?()
            return perform(executable, arguments, first, next)
        }
    }

    var calls: [[String: Any]] { messages.filter { $0["method"] as? String == "tools/call" } }

    private func perform(_ executable: URL, _ arguments: [String], _ first: Data?,
                         _ next: (@Sendable (Data) -> LiveTendStep)?) -> LiveTendRun {
        argv.append(arguments)
        var run = LiveTendRun()
        guard launches, executable.path == "/fake/tend", arguments == ["mcp"] else { return run }
        run.launched = true
        var pending: [String] = []
        func deliver(_ data: Data) {
            run.writes += 1
            writes.append(data)
            for part in data.split(separator: 0x0A) {
                guard let message = (try? JSONSerialization.jsonObject(with: Data(part))) as? [String: Any] else { continue }
                messages.append(message)
                pending += server(message)
            }
        }
        if let first { deliver(first) }
        guard let next else { return run }
        while !pending.isEmpty {
            let line = Data(pending.removeFirst().utf8)
            switch next(line) {
            case .wait: continue
            case .write(let data): deliver(data)
            case .done:
                run.reply = line
                return run
            }
        }
        run.clean = true
        run.status = 0
        return run
    }
}

/// Fake mailbox. Previews answer from `agents[pane]` (missing: nil) after
/// `delay`; a cancelled preview answers nil. Sends answer `delivery`.
final class FakeMailbox: LiveTendMailboxDriving, @unchecked Sendable {
    private let lock = NSLock()
    private var _agents: [String: LiveAgentDestination] = [:]
    private var _previewed: [String] = []
    private var _sockets: Set<String> = []
    private var _sent: [LiveAgentRequest] = []
    private var inFlight = 0, _widest = 0
    let delay: UInt64
    let delivery: LiveAgentDelivery
    /// Runs at the start of each preview, e.g. to advance a fake clock.
    let elapse: (@Sendable () -> Void)?

    init(_ agents: [String: LiveAgentDestination] = [:], delay: UInt64 = 0, delivery: LiveAgentDelivery = .unavailable,
         elapse: (@Sendable () -> Void)? = nil) {
        _agents = agents
        self.delay = delay
        self.delivery = delivery
        self.elapse = elapse
    }

    var agents: [String: LiveAgentDestination] {
        get { lock.withLock { _agents } }
        set { lock.withLock { _agents = newValue } }
    }
    var previewed: [String] { lock.withLock { _previewed } }
    var sockets: Set<String> { lock.withLock { _sockets } }
    var sent: [LiveAgentRequest] { lock.withLock { _sent } }
    var widest: Int { lock.withLock { _widest } }

    func preview(pane: String, socket: String) async -> LiveAgentDestination? {
        lock.withLock {
            _previewed.append(pane)
            _sockets.insert(socket)
            inFlight += 1
            _widest = max(_widest, inFlight)
        }
        elapse?()
        if delay > 0 { try? await Task.sleep(nanoseconds: delay) }
        let cancelled = Task.isCancelled
        return lock.withLock {
            inFlight -= 1
            return cancelled ? nil : _agents[pane]
        }
    }

    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {
        lock.withLock { _sent.append(request) }
        return delivery
    }
}

func transport(_ fake: FakeTend, _ mailbox: any LiveTendMailboxDriving, located: Counter = Counter()) -> LiveTendTransport {
    LiveTendTransport(runner: fake, locator: { located.bump(); return URL(fileURLWithPath: "/fake/tend") },
                      mailbox: mailbox)
}

/// A monotonic clock that moves only when told to: no sleeps, no wall time.
final class FakeClock: @unchecked Sendable {
    private let lock = NSLock()
    private var value: TimeInterval = 1_000
    var now: TimeInterval { lock.withLock { value } }
    func advance(_ seconds: TimeInterval) { lock.withLock { value += seconds } }
}

func budgeted(_ fake: FakeTend, _ mailbox: FakeMailbox, _ clock: FakeClock,
              budget: TimeInterval = LiveTendTransport.refreshBudget) -> LiveTendTransport {
    LiveTendTransport(runner: fake, locator: { URL(fileURLWithPath: "/fake/tend") }, mailbox: mailbox,
                      clock: { clock.now }, budget: budget)
}

func request(_ d: LiveAgentDestination, _ text: String, execute: Bool = false) -> LiveAgentRequest {
    let dispatch = UUID(uuidString: "6F9619FF-8B86-D011-B42D-00C04FC964FF") ?? UUID()
    return LiveAgentRequest(destination: d, text: text, execute: execute, dispatchID: dispatch)
}

func throwsUnavailable(_ t: LiveTendTransport) async -> Bool {
    do { _ = try await t.destinations(); return false } catch { return !(error is CancellationError) }
}

// MARK: - Messages

@MainActor func messageChecks(_ r: Report) {
    let initialize = LiveTendTransport.initialize.flatMap { LiveTendTransport.object($0.dropLast()) } ?? [:]
    let params = initialize["params"] as? [String: Any] ?? [:]
    r.check(initialize["method"] as? String == "initialize" && LiveTendTransport.number(initialize["id"]) == 1, "initialize id")
    r.check(params["protocolVersion"] as? String == "2024-11-05", "protocol version")
    r.check((params["capabilities"] as? [String: Any])?.isEmpty == true, "empty capabilities")
    r.check(params["clientInfo"] as? [String: String] == ["name": "Haejo", "version": "1"], "client info")
    let initialized = LiveTendTransport.initialized.flatMap { LiveTendTransport.object($0.dropLast()) } ?? [:]
    r.check(initialized["method"] as? String == "notifications/initialized" && initialized["id"] == nil, "initialized")

    let call = Data("{\"id\":2}\n".utf8)
    let step = LiveTendTransport.conversation(call: call)
    let good = reply(1, ["protocolVersion": "2024-11-05", "serverInfo": ["name": "tend"]] as [String: Any])
    r.check(step(Data(good.utf8)) == .write((LiveTendTransport.initialized ?? Data()) + call), "init answered with call")
    let imposter = reply(1, ["protocolVersion": "2024-11-05", "serverInfo": ["name": "other"]] as [String: Any])
    r.check(step(Data(imposter.utf8)) == .done, "wrong server ends")
    r.check(step(Data(json(["jsonrpc": "2.0", "id": 1, "error": ["code": 1] as [String: Any]] as [String: Any]).utf8)) == .done,
            "init error ends")
    r.check(step(Data(reply("1", ["serverInfo": ["name": "tend"]]).utf8)) == .wait, "string id ignored")
    r.check(step(Data(reply(true, ["serverInfo": ["name": "tend"]]).utf8)) == .wait, "bool id ignored")
    r.check(step(Data("{\"jsonrpc\":\"2.0\",\"method\":\"ping\",\"id\":1}".utf8)) == .wait, "server request ignored")
    r.check(step(Data("not json".utf8)) == .wait, "garbage ignored")
    r.check(step(Data(reply(2, [:] as [String: Any]).utf8)) == .done, "id 2 ends")

    r.check(LiveTendTransport.pane("%42") && !LiveTendTransport.pane("%") && !LiveTendTransport.pane("42")
            && !LiveTendTransport.pane("%4 2") && !LiveTendTransport.pane("%12345678901") && !LiveTendTransport.pane("%٤٢"),
            "pane shape")
    r.check(!LiveTendTransport.plain("a\u{202E}b", limit: 64) && !LiveTendTransport.plain(" a", limit: 64)
            && !LiveTendTransport.plain("a\nb", limit: 64) && LiveTendTransport.plain("해조 work", limit: 64), "plain text")
}

// MARK: - Destinations

@MainActor func destinationChecks(_ r: Report) async {
    let agents: [[String: Any]] = [
        agent("%31"), agent("%32", kind: "claude_code", state: "working"),
        agent("%33", state: "stopped"), agent("%34", kind: "shell"), agent("%35; rm -rf /"), agent("%36", cwd: "/x\ny"),
        agent("%37", session: "work\u{202E}"), agent("%31"), agent("%38"), agent("%39"), agent("%40"),
        agent("%41", cwd: "relative"), agent("%42", socket: "de fault"), agent("%43", session: "a\u{7}"),
        agent("%44", kind: "Codex"), ["error": "boom", "pane": "%45"],
        // Each previews as a different agent than the one listed.
        agent("%46"), agent("%47"), agent("%48"), agent("%49"), agent("%50"),
    ]
    let fake = FakeTend()
    fake.server = tend(status: status(agents))
    let mailbox = FakeMailbox([
        "%31": destination("%31"), "%32": destination("%32", kind: "claude_code", id: uuid(32)),
        // %38 absent: the mailbox refused it (draining, worker, stopped…).
        "%39": destination("%39", id: "1111"), "%40": destination("%40", id: ""),
        "%46": destination("%47", id: uuid(46)), "%47": destination("%47", id: uuid(47), socket: "other"),
        "%48": destination("%48", kind: "claude_code", id: uuid(48)), "%49": destination("%49", id: uuid(49), session: "other"),
        "%50": destination("%50", id: uuid(50), project: "/Users/example/other"),
    ])
    let list = (try? await transport(fake, mailbox).destinations()) ?? []
    r.check(list == [destination("%31"), destination("%32", kind: "claude_code", id: uuid(32))], "filtered destinations \(list)")
    r.check(Set(mailbox.previewed) == ["%31", "%32", "%38", "%39", "%40", "%46", "%47", "%48", "%49", "%50"]
            && mailbox.previewed.count == 10 && mailbox.sockets == ["default"], "only valid, deduplicated panes previewed")
    r.check(fake.argv == [["mcp"]], "one tend mcp, nothing else launched")
    let statusCall = fake.calls.first ?? [:]
    let statusArguments = arguments(statusCall)
    r.check(toolName(statusCall) == "tend_status" && Array(statusArguments.keys) == ["include_capture"]
            && isBool(statusArguments["include_capture"], false) && fake.calls.count == 1, "status arguments")
    r.check(fake.messages.map { $0["method"] as? String ?? "" } == ["initialize", "notifications/initialized", "tools/call"],
            "status message order")
    r.check(fake.writes.count == 2, "init then initialized+call")
    r.check(mailbox.sent.isEmpty, "listing never sends")

    // A pane listed twice with different details, or one agent session behind two panes, is ambiguous.
    let twice = FakeTend()
    twice.server = tend(status: status([agent("%60"), agent("%60", session: "other"), agent("%61"), agent("%62"),
                                        agent("%63"), agent("%64")]))
    let shared = FakeMailbox(["%60": destination("%60", id: uuid(60)), "%61": destination("%61", id: uuid(61)),
                              "%62": destination("%62", id: uuid(61).lowercased()),
                              "%63": destination("%63", id: uuid(63)), "%64": destination("%64", id: uuid(64))])
    let unique = (try? await transport(twice, shared).destinations()) ?? []
    r.check(unique.map(\.pane) == ["%63", "%64"] && !shared.previewed.contains("%60"), "ambiguities dropped \(unique)")

    // Thirteen destinations all listed, last included; at most four previews in flight.
    let thirteen = FakeTend()
    thirteen.server = tend(status: status((1...13).map { agent("%\($0)") }))
    var rows: [String: LiveAgentDestination] = [:]
    for n in 1...13 { rows["%\(n)"] = destination("%\(n)", id: uuid(n)) }
    let paced = FakeMailbox(rows, delay: 20_000_000)
    let all = (try? await transport(thirteen, paced).destinations()) ?? []
    r.check(all.map(\.pane) == (1...13).map { "%\($0)" }, "thirteen listed in order \(all.map(\.pane))")
    r.check(paced.widest <= LiveTendTransport.previewWidth && paced.widest >= 2, "previews bounded \(paced.widest)")

    // Hundreds listed: the first candidateLimit are previewed and kept.
    let crowd = FakeTend()
    crowd.server = tend(status: status((100..<400).map { agent("%\($0)") }))
    var many: [String: LiveAgentDestination] = [:]
    for n in 100..<400 { many["%\(n)"] = destination("%\(n)", id: uuid(n)) }
    let wide = FakeMailbox(many)
    let capped = (try? await transport(crowd, wide).destinations()) ?? []
    r.check(LiveTendTransport.candidateLimit == 100 && capped.map(\.pane) == (100..<200).map { "%\($0)" }
            && wide.previewed.count == 100 && wide.widest <= LiveTendTransport.previewWidth, "bounded at 100")

    // No stale rows: each listing reflects only the current status and previews.
    let again = FakeTend()
    again.server = tend(status: status([agent("%31"), agent("%32")]))
    let live = FakeMailbox(["%31": destination("%31", id: uuid(31)), "%32": destination("%32", id: uuid(32))])
    let subject = transport(again, live)
    let before = (try? await subject.destinations()) ?? []
    live.agents = ["%31": destination("%31", id: uuid(31))]
    let after = (try? await subject.destinations()) ?? []
    again.server = tend(status: status([agent("%32")]))
    let gone = (try? await subject.destinations()) ?? [destination("%1")]
    r.check(before.count == 2 && after.map(\.pane) == ["%31"] && gone.isEmpty, "fresh every time")

    func empty() -> FakeMailbox { FakeMailbox(["%31": destination("%31")]) }
    let imposter = FakeTend(), quiet = empty()
    imposter.server = tend(status: status([agent("%31")]), name: "not-tend")
    r.check(await throwsUnavailable(transport(imposter, quiet)) && imposter.calls.isEmpty && quiet.previewed.isEmpty,
            "imposter server: no tool call")
    let toolError = FakeTend()
    toolError.server = tend(status: status([agent("%31")]), statusError: true)
    r.check(await throwsUnavailable(transport(toolError, empty())), "tool error throws")
    let garbage = FakeTend()
    garbage.server = tend(status: "agents: none")
    r.check(await throwsUnavailable(transport(garbage, empty())), "non-JSON status throws")
    let down = FakeTend()
    down.launches = false
    r.check(await throwsUnavailable(transport(down, empty())), "launch failure throws")
    let nowhere = LiveTendTransport(runner: FakeTend(), locator: { nil }, mailbox: empty())
    r.check(await throwsUnavailable(nowhere), "no tend throws")
    r.check(((try? await transport(FakeTend(), empty()).destinations()) ?? [destination("%1")]).isEmpty, "no agents is empty")

    let early = FakeTend(), untouched = empty()
    early.server = tend(status: status([agent("%31")]))
    let earlySubject = transport(early, untouched)
    let task = Task { try await earlySubject.destinations() }
    task.cancel()
    do { _ = try await task.value; r.check(false, "cancelled destinations returned") } catch {
        r.check(error is CancellationError && early.argv.isEmpty && untouched.previewed.isEmpty, "cancelled destinations")
    }

    // Cancelled while previews are in flight: throws promptly, starts no more.
    let slowTend = FakeTend()
    slowTend.server = tend(status: status((1...13).map { agent("%\($0)") }))
    let slow = FakeMailbox(rows, delay: 5_000_000_000)
    let slowSubject = transport(slowTend, slow)
    let start = Date()
    let pending = Task { try await slowSubject.destinations() }
    try? await Task.sleep(nanoseconds: 100_000_000)
    pending.cancel()
    do { _ = try await pending.value; r.check(false, "cancelled mid-preview returned") } catch {
        r.check(error is CancellationError && Date().timeIntervalSince(start) < 2
                && slow.previewed.count <= LiveTendTransport.previewWidth, "cancelled mid-preview \(slow.previewed.count)")
    }
}

// MARK: - Whole-refresh budget

/// Simulated slow lists on a fake clock: each preview "takes" `step` seconds
/// by advancing the clock as it starts. Deterministic, no sleeps.
@MainActor func budgetChecks(_ r: Report) async {
    r.check(LiveTendTransport.refreshBudget >= 6 && LiveTendTransport.refreshBudget <= 8
            && LiveTendTransport.statusTimeout < LiveTendTransport.refreshBudget, "budget constants")
    let a = LiveTendTransport.monotonic(), b = LiveTendTransport.monotonic()
    r.check(a > 0 && b >= a, "monotonic clock")

    func rows(_ range: ClosedRange<Int>, only keep: (Int) -> Bool = { _ in true }) -> [String: LiveAgentDestination] {
        var found: [String: LiveAgentDestination] = [:]
        for n in range where keep(n) { found["%\(n)"] = destination("%\(n)", id: uuid(n)) }
        return found
    }
    func listing(_ range: ClosedRange<Int>) -> FakeTend {
        let fake = FakeTend()
        fake.server = tend(status: status(range.map { agent("%\($0)") }))
        return fake
    }

    // 100 slow previews (1 s each against an 8 s budget): no new preview once
    // the budget is spent, the rest cancelled, and the refresh is unavailable
    // rather than the confirmed part of the list.
    let clock = FakeClock()
    let crowd = listing(100...199)
    let slow = FakeMailbox(rows(100...199), elapse: { clock.advance(1) })
    let start = clock.now
    r.check(await throwsUnavailable(budgeted(crowd, slow, clock)), "slow list exhausts budget")
    let previewed = slow.previewed.count
    r.check(previewed >= 8 && previewed <= 8 + LiveTendTransport.previewWidth, "previews stop at budget \(previewed)")
    r.check(clock.now - start <= 8 + Double(LiveTendTransport.previewWidth), "bounded simulated time \(clock.now - start)")
    r.check(slow.widest <= LiveTendTransport.previewWidth && slow.sent.isEmpty, "budget keeps width, never sends")
    r.check(crowd.timeouts == [LiveTendTransport.statusTimeout], "status capped by its own timeout")

    // A partial (mostly refused) slow list is not shown either.
    let partialClock = FakeClock()
    let partial = FakeMailbox(rows(1...13, only: { $0 % 3 == 0 }), elapse: { partialClock.advance(1) })
    r.check(await throwsUnavailable(budgeted(listing(1...13), partial, partialClock)), "partial slow list unavailable")

    // The budget is checked at results too: the last answer arriving at the
    // deadline makes the refresh unavailable, even with all four confirmed.
    let edgeClock = FakeClock()
    let edge = FakeMailbox(rows(1...4), elapse: { edgeClock.advance(2) })
    r.check(await throwsUnavailable(budgeted(listing(1...4), edge, edgeClock)) && edge.previewed.count == 4,
            "deadline at last result")

    // Slow but within budget: the whole list, in order.
    let okClock = FakeClock()
    let steady = FakeMailbox(rows(1...13), elapse: { okClock.advance(0.5) })
    let full = (try? await budgeted(listing(1...13), steady, okClock).destinations()) ?? []
    r.check(full.map(\.pane) == (1...13).map { "%\($0)" } && steady.widest <= LiveTendTransport.previewWidth,
            "within budget lists all \(full.map(\.pane))")

    // The status call counts against the same budget.
    let statusClock = FakeClock()
    let stalled = listing(1...13)
    stalled.elapse = { statusClock.advance(LiveTendTransport.refreshBudget) }
    let untouched = FakeMailbox(rows(1...13))
    r.check(await throwsUnavailable(budgeted(stalled, untouched, statusClock)) && untouched.previewed.isEmpty,
            "slow status spends the budget: no preview")
    let shortClock = FakeClock()
    let short = listing(1...1)
    _ = try? await budgeted(short, FakeMailbox(rows(1...1)), shortClock, budget: 3).destinations()
    r.check(short.timeouts == [3], "status timeout limited to remaining budget \(short.timeouts)")
    let none = listing(1...1), noneBox = FakeMailbox(rows(1...1))
    r.check(await throwsUnavailable(budgeted(none, noneBox, FakeClock(), budget: 0))
            && none.argv.isEmpty && noneBox.previewed.isEmpty, "no budget: nothing launched")

    // Each refresh gets a fresh budget.
    let againClock = FakeClock()
    let again = listing(1...2)
    let twice = FakeMailbox(rows(1...2), elapse: { againClock.advance(3) })
    let subject = budgeted(again, twice, againClock)
    let first = (try? await subject.destinations()) ?? []
    let second = (try? await subject.destinations()) ?? []
    r.check(first.count == 2 && second.count == 2, "budget is per refresh")
}

// MARK: - Unassigned (GUI/headless) agents

/// Tend 0.10.82's unassigned row shape: no `session` key, `host` is the pane
/// backend kind (`tmux`), not a network host.
func loose(_ pane: String, kind: String = "codex", state: String = "working", cwd: String = "/repo",
           socket: String = "default", host: Any = "tmux") -> [String: Any] {
    ["host": host, "pane": pane, "socket": socket, "cwd": cwd, "kind": kind, "state": state,
     "last_activity_at": [String: Any]()]
}

func split(_ agents: [[String: Any]], _ unassigned: Any) -> String {
    json(["agents": agents, "unassigned_agents": unassigned] as [String: Any])
}

@MainActor func unassignedChecks(_ r: Report) async {
    // The shape real tend 0.10.82 advertises, exactly (host is the backend kind).
    let real = "{\"agents\":[],\"unassigned_agents\":[{\"host\":\"tmux\",\"pane\":\"%20241\",\"socket\":\"default\","
        + "\"cwd\":\"/repo\",\"kind\":\"codex\",\"state\":\"working\",\"last_activity_at\":{}}]}"
    let primary = destination("%20241", id: uuid(20241), session: "main", project: "/repo")
    let exact = FakeTend()
    exact.server = tend(status: real)
    let box = FakeMailbox(["%20241": primary])
    let list = (try? await transport(exact, box).destinations()) ?? []
    r.check(list == [primary], "unassigned exact \(list)")
    r.check(box.previewed == ["%20241"] && box.sockets == ["default"] && box.sent.isEmpty
            && onlyStatus(exact, calls: 1), "unassigned: one status call, one preview, no send")

    // Host: absent, `tmux` and legacy `local` are local tmux panes; on
    // assigned rows too. Every exact preview check still applies.
    var bare = loose("%60")
    bare.removeValue(forKey: "host")
    var assignedTmux: [String: Any] = agent("%63", cwd: "/repo")
    assignedTmux["host"] = "tmux"
    var assignedLocal: [String: Any] = agent("%64", cwd: "/repo")
    assignedLocal["host"] = "local"
    let hosts = FakeTend()
    hosts.server = tend(status: split([assignedTmux, assignedLocal], [bare, loose("%61"), loose("%62", host: "local")]))
    var hostRows: [String: LiveAgentDestination] = [:]
    for n in 60...62 { hostRows["%\(n)"] = destination("%\(n)", id: uuid(n), session: "main", project: "/repo") }
    for n in 63...64 { hostRows["%\(n)"] = destination("%\(n)", id: uuid(n), project: "/repo") }
    let hostBox = FakeMailbox(hostRows)
    let hostList = (try? await transport(hosts, hostBox).destinations()) ?? []
    r.check(hostList.map(\.pane) == ["%63", "%64", "%60", "%61", "%62"] && hostBox.sent.isEmpty,
            "local tmux hosts accepted \(hostList.map(\.pane))")
    for (host, label) in [("tmux", "tmux"), ("local", "local")] {
        let one = FakeTend()
        one.server = tend(status: split([], [loose("%65", host: host)]))
        let wrong = FakeMailbox(["%65": destination("%65", id: uuid(65), session: "main", project: "/elsewhere")])
        r.check(((try? await transport(one, wrong).destinations()) ?? [primary]).isEmpty,
                "host \(label): preview must still match exactly")
    }

    // Stale or failed previews: refused, missing, or anything listed differs.
    let stale = FakeTend()
    stale.server = tend(status: split([], ["%1", "%2", "%3", "%4", "%5", "%6", "%7", "%8", "%9"].map { loose($0) }))
    let staleBox = FakeMailbox([
        // %1 absent: preview failed or the agent went away.
        "%2": destination("%2", id: uuid(2), session: "main", project: "/other"),
        "%3": destination("%3", kind: "claude_code", id: uuid(3), session: "main", project: "/repo"),
        "%4": destination("%4", id: uuid(4), session: "main", project: "/repo", socket: "other"),
        "%5": destination("%9", id: uuid(5), session: "main", project: "/repo"),
        "%6": destination("%6", id: uuid(6), session: "", project: "/repo"),
        "%7": destination("%7", id: uuid(7), session: "a\u{202E}", project: "/repo"),
        "%8": destination("%8", id: "not-a-uuid", session: "main", project: "/repo"),
        "%9": destination("%9", id: uuid(9), session: " main", project: "/repo"),
    ])
    let staleList = (try? await transport(stale, staleBox).destinations()) ?? [primary]
    r.check(staleList.isEmpty && staleBox.previewed.count == 9 && staleBox.sent.isEmpty, "stale previews refused \(staleList)")

    // Malformed rows are never previewed; assigned rows still need a session.
    var noSession = agent("%20")
    noSession.removeValue(forKey: "session")
    var nullSession = loose("%21")
    nullSession["session"] = NSNull()
    var numberSession = loose("%22")
    numberSession["session"] = 7
    var noCwd = loose("%23")
    noCwd.removeValue(forKey: "cwd")
    var errored = loose("%24")
    errored["error"] = "boom"
    let bad: [[String: Any]] = [nullSession, numberSession, noCwd, errored, loose("%25", state: "stopped"),
                                loose("%26", kind: "shell"), loose("%27", cwd: "relative"), loose("%28", socket: "de fault"),
                                loose("%29", host: "remote"), loose("%30", host: NSNull()), loose("%3 1"),
                                loose("%32", host: "herdr"), loose("%33", host: 1), loose("%37", host: "TMUX"),
                                loose("%38", host: "tmux "), loose("%39", host: "remote-mac")]
    // Assigned rows on another host or backend are refused as well.
    let foreignHosts: [(String, Any)] = [("%34", "remote"), ("%35", NSNull()), ("%36", "herdr")]
    let foreign: [[String: Any]] = foreignHosts.map { pane, host in
        var row: [String: Any] = agent(pane, cwd: "/repo")
        row["host"] = host
        return row
    }
    let malformed = FakeTend()
    malformed.server = tend(status: split([noSession] + foreign, bad))
    var all: [String: LiveAgentDestination] = [:]
    for n in 20...39 { all["%\(n)"] = destination("%\(n)", id: uuid(n), session: "main", project: "/repo") }
    for n in 34...36 { all["%\(n)"] = destination("%\(n)", id: uuid(n), project: "/repo") }
    let malformedBox = FakeMailbox(all)
    let none = (try? await transport(malformed, malformedBox).destinations()) ?? [primary]
    r.check(none.isEmpty && malformedBox.previewed.isEmpty, "malformed rows never previewed \(malformedBox.previewed)")
    let wrongShape = FakeTend()
    wrongShape.server = tend(status: split([], "x"))
    r.check(await throwsUnavailable(transport(wrongShape, FakeMailbox())), "non-array unassigned throws")

    // Ambiguity: a pane both assigned and unassigned, two panes behind one
    // agent session, and an unassigned pane resolving to an assigned agent.
    let ambiguous = FakeTend()
    ambiguous.server = tend(status: split([agent("%40", cwd: "/repo"), agent("%43", cwd: "/repo")],
                                          [loose("%40"), loose("%41"), loose("%42"), loose("%44"), loose("%45"), loose("%41")]))
    let ambiguousBox = FakeMailbox([
        "%40": destination("%40", id: uuid(40), project: "/repo"),
        "%41": destination("%41", id: uuid(41), session: "main", project: "/repo"),
        "%42": destination("%42", id: uuid(41), session: "main", project: "/repo"),
        "%43": destination("%43", id: uuid(43), project: "/repo"),
        "%44": destination("%44", id: uuid(43), session: "main", project: "/repo"),
        "%45": destination("%45", id: uuid(45), session: "main", project: "/repo"),
    ])
    let kept = (try? await transport(ambiguous, ambiguousBox).destinations()) ?? []
    r.check(kept.map(\.pane) == ["%45"] && !ambiguousBox.previewed.contains("%40")
            && ambiguousBox.previewed.filter { $0 == "%41" }.count == 1 && ambiguousBox.sent.isEmpty,
            "unassigned ambiguities dropped \(kept.map(\.pane))")

    // An unassigned row that does list a session is matched exactly.
    var listed = loose("%50")
    listed["session"] = "main"
    let withSession = FakeTend()
    withSession.server = tend(status: split([], [listed, loose("%51")]))
    let sessionBox = FakeMailbox(["%50": destination("%50", id: uuid(50), session: "other", project: "/repo"),
                                  "%51": destination("%51", id: uuid(51), session: "main", project: "/repo")])
    let matched = (try? await transport(withSession, sessionBox).destinations()) ?? []
    r.check(matched.map(\.pane) == ["%51"], "listed session must match \(matched.map(\.pane))")
}

func onlyStatus(_ t: FakeTend, calls: Int) -> Bool {
    t.argv == [["mcp"]] && t.calls.count == calls && t.calls.allSatisfy { toolName($0) == "tend_status" }
}

// MARK: - Progressive scan

/// Previews of `closed` panes wait until released (or cancelled, then nil):
/// slow and late agents without wall-clock timing.
final class GateMailbox: LiveTendMailboxDriving, @unchecked Sendable {
    private let lock = NSLock()
    private let agents: [String: LiveAgentDestination]
    private var closed: Set<String>
    private var _previewed: [String] = []
    private var inFlight = 0, _widest = 0, _sent = 0

    init(_ agents: [String: LiveAgentDestination], closed: Set<String>) {
        self.agents = agents
        self.closed = closed
    }

    var previewed: [String] { lock.withLock { _previewed } }
    var widest: Int { lock.withLock { _widest } }
    var sent: Int { lock.withLock { _sent } }
    func release(_ panes: Set<String>) { lock.withLock { closed.subtract(panes) } }
    func close(_ panes: Set<String>) { lock.withLock { closed.formUnion(panes) } }

    func preview(pane: String, socket: String) async -> LiveAgentDestination? {
        lock.withLock {
            _previewed.append(pane)
            inFlight += 1
            _widest = max(_widest, inFlight)
        }
        while lock.withLock({ closed.contains(pane) }), !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        let cancelled = Task.isCancelled
        return lock.withLock {
            inFlight -= 1
            return cancelled ? nil : agents[pane]
        }
    }

    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {
        lock.withLock { _sent += 1 }
        return .unavailable
    }
}

/// Every snapshot a scan handed out, in order.
final class Updates: @unchecked Sendable {
    private let lock = NSLock()
    private var _all: [LiveAgentScan] = []
    func add(_ scan: LiveAgentScan) { lock.withLock { _all.append(scan) } }
    var all: [LiveAgentScan] { lock.withLock { _all } }
    var panes: [[String]] { all.map { $0.destinations.map(\.pane) } }
}

/// Polls `condition` (short sleeps, bounded) so a missing event fails instead of hanging.
@MainActor func eventually(_ seconds: Double = 5, _ condition: () -> Bool) async -> Bool {
    let end = Date().addingTimeInterval(seconds)
    while !condition() {
        if Date() > end { return false }
        try? await Task.sleep(nanoseconds: 2_000_000)
    }
    return true
}

@MainActor func progressiveChecks(_ r: Report) async {
    r.check(LiveTendTransport.scanBudget > LiveTendTransport.refreshBudget && LiveTendTransport.scanBudget <= 40,
            "scan budget \(LiveTendTransport.scanBudget)")
    let _: any LiveAgentProgressiveTransport = transport(FakeTend(), FakeMailbox())
    func listing(_ rows: [[String: Any]]) -> FakeTend {
        let fake = FakeTend()
        fake.server = tend(status: status(rows))
        return fake
    }
    func rows(_ range: ClosedRange<Int>) -> [String: LiveAgentDestination] {
        var found: [String: LiveAgentDestination] = [:]
        for n in range { found["%\(n)"] = destination("%\(n)", id: uuid(n)) }
        return found
    }

    // Usable before the list ends: the quick agent is shown while five others are still slow.
    let quick = listing((1...6).map { agent("%\($0)") })
    let gate = GateMailbox(rows(1...6), closed: ["%2", "%3", "%4", "%5", "%6"])
    let seen = Updates()
    let subject = transport(quick, gate)
    let running = Task { try await subject.scan { seen.add($0) } }
    r.check(await eventually { !seen.all.isEmpty }, "a snapshot before the scan ends")
    r.check(seen.panes == [["%1"]] && seen.all.allSatisfy { $0.progress == .scanning }, "first agent at once \(seen.panes)")
    gate.release(["%4"])
    r.check(await eventually { seen.panes.last == ["%1", "%4"] }, "a late agent is appended \(seen.panes)")
    gate.release(["%2", "%3", "%5", "%6"])
    let whole = try? await running.value
    r.check(whole?.progress == .complete && Set(whole?.destinations.map(\.pane) ?? []) == Set((1...6).map { "%\($0)" })
            && whole?.destinations.prefix(2).map(\.pane) == ["%1", "%4"], "complete, in arrival order")
    r.check(zip(seen.panes, seen.panes.dropFirst()).allSatisfy { Array($1.prefix($0.count)) == $0 }
            && seen.panes.last == whole?.destinations.map(\.pane), "shown rows keep their place \(seen.panes)")
    r.check(gate.widest <= LiveTendTransport.previewWidth && gate.sent == 0 && onlyStatus(quick, calls: 1),
            "one status call, bounded previews, no send")

    // A shown agent whose session later turns up behind another pane leaves, with that pane.
    let twin = listing([agent("%1"), agent("%2"), agent("%3")])
    let twinGate = GateMailbox(["%1": destination("%1", id: uuid(1)), "%2": destination("%2", id: uuid(2)),
                                "%3": destination("%3", id: uuid(1))], closed: ["%3"])
    let twinSeen = Updates()
    let twinSubject = transport(twin, twinGate)
    let twinRun = Task { try await twinSubject.scan { twinSeen.add($0) } }
    r.check(await eventually { twinSeen.panes.last == ["%1", "%2"] || twinSeen.panes.last == ["%2", "%1"] },
            "both shown before the twin \(twinSeen.panes)")
    twinGate.release(["%3"])
    let untwinned = try? await twinRun.value
    r.check(untwinned?.destinations.map(\.pane) == ["%2"] && untwinned?.progress == .complete
            && twinSeen.panes.last == ["%2"] && !twinSeen.panes.contains { $0.contains("%3") },
            "every occurrence of a duplicate removed \(twinSeen.panes)")

    // Working rows are previewed first; nothing else changes. Cancelled: throws, nothing more shown.
    let mixed = listing([agent("%1"), agent("%2"), agent("%3"), agent("%4"), agent("%5", state: "working"),
                         agent("%6", kind: "claude_code", state: "working")])
    var mixedRows = rows(1...5)
    mixedRows["%6"] = destination("%6", kind: "claude_code", id: uuid(6))
    let held = GateMailbox(mixedRows, closed: Set((1...6).map { "%\($0)" }))
    let heldSeen = Updates()
    let heldSubject = transport(mixed, held)
    let started = Date()
    let heldRun = Task { try await heldSubject.scan { heldSeen.add($0) } }
    r.check(await eventually { held.previewed.count == LiveTendTransport.previewWidth }, "four previews in flight")
    r.check(Set(held.previewed) == ["%5", "%6", "%1", "%2"], "working first \(held.previewed)")
    heldRun.cancel()
    do { _ = try await heldRun.value; r.check(false, "cancelled scan returned") } catch {
        r.check(error is CancellationError && heldSeen.all.isEmpty && Date().timeIntervalSince(started) < 3
                && held.previewed.count == LiveTendTransport.previewWidth, "cancelled scan")
    }
    r.check(LiveTendTransport.prioritized([], working: ["x"]).isEmpty
            && LiveTendTransport.working([agent("%1", state: "working"), agent("%2"), ["state": "working"]])
                == ["default\u{0}%1"], "working set")

    // Same strict filters and exact previews as destinations().
    let strictRows: [[String: Any]] = [agent("%31"), agent("%32", state: "stopped"), agent("%33", kind: "shell"),
                                       agent("%34"), agent("%35"), agent("%36", state: "working"),
                                       agent("%37"), agent("%37", session: "other"), ["error": "boom", "pane": "%38"]]
    let strictBox = FakeMailbox(["%31": destination("%31", id: uuid(31)), "%32": destination("%32", id: uuid(32)),
                                 "%33": destination("%33", id: uuid(33)),
                                 "%34": destination("%34", id: uuid(34), project: "/elsewhere"),
                                 "%36": destination("%36", id: uuid(36)), "%37": destination("%37", id: uuid(37))])
    let strict = (try? await transport(listing(strictRows), strictBox).scan { _ in }) ?? LiveAgentScan(destinations: [], progress: .partial)
    let plain = (try? await transport(listing(strictRows), strictBox).destinations()) ?? []
    r.check(strict.progress == .complete && Set(strict.destinations.map(\.pane)) == ["%31", "%36"]
            && Set(plain.map(\.pane)) == ["%31", "%36"], "same filters \(strict.destinations.map(\.pane))")

    // Slow list on a fake clock: past scanBudget the scan ends partial with what was confirmed in time.
    let clock = FakeClock()
    let crowd = listing((100...129).map { agent("%\($0)") })
    var many: [String: LiveAgentDestination] = [:]
    for n in 100...129 { many["%\(n)"] = destination("%\(n)", id: uuid(n)) }
    let slow = FakeMailbox(many, elapse: { clock.advance(3) })
    let slowSeen = Updates()
    let start = clock.now
    let budgetSubject = LiveTendTransport(runner: crowd, locator: { URL(fileURLWithPath: "/fake/tend") }, mailbox: slow,
                                          clock: { clock.now })
    let cut = try? await budgetSubject.scan { slowSeen.add($0) }
    r.check(cut?.progress == .partial && cut?.destinations.isEmpty == false
            && cut?.destinations == slowSeen.all.last?.destinations, "partial after the scan budget")
    r.check(slow.previewed.count < 30 && slow.widest <= LiveTendTransport.previewWidth && slow.sent.isEmpty
            && clock.now - start <= LiveTendTransport.scanBudget + 3 * Double(LiveTendTransport.previewWidth),
            "bounded \(slow.previewed.count) \(clock.now - start)")
    r.check(crowd.timeouts == [LiveTendTransport.statusTimeout], "status keeps its own cap")

    // No status, no partial list: throws before any snapshot or preview.
    func fails(_ fake: FakeTend, _ box: FakeMailbox, clock: FakeClock = FakeClock()) async -> Bool {
        let none = Updates()
        let t = LiveTendTransport(runner: fake, locator: { URL(fileURLWithPath: "/fake/tend") }, mailbox: box,
                                  clock: { clock.now })
        do { _ = try await t.scan { none.add($0) }; return false } catch {
            return !(error is CancellationError) && none.all.isEmpty && box.previewed.isEmpty
        }
    }
    let toolError = listing([agent("%31")])
    toolError.server = tend(status: status([agent("%31")]), statusError: true)
    r.check(await fails(toolError, FakeMailbox(rows(31...31))), "status error: nothing shown")
    let imposter = FakeTend()
    imposter.server = tend(status: status([agent("%31")]), name: "not-tend")
    r.check(await fails(imposter, FakeMailbox(rows(31...31))), "imposter: nothing shown")
    let stalledClock = FakeClock()
    let stalled = listing([agent("%31")])
    stalled.elapse = { stalledClock.advance(LiveTendTransport.scanBudget) }
    r.check(await fails(stalled, FakeMailbox(rows(31...31)), clock: stalledClock), "status past the budget: nothing shown")
}

// MARK: - Preferred candidate (ordering only)

/// Every (pane, socket) a preferCandidate closure was asked about.
final class Asked: @unchecked Sendable {
    private let lock = NSLock()
    private var _all: [[String]] = []
    func add(_ pane: String, _ socket: String) { lock.withLock { _all.append([pane, socket]) } }
    var all: [[String]] { lock.withLock { _all } }
}

func prefer(_ panes: Set<String>, socket: String = "default", asked: Asked = Asked()) -> @Sendable (String, String) -> Bool {
    { pane, s in
        asked.add(pane, s)
        return panes.contains(pane) && s == socket
    }
}

@MainActor func preferenceChecks(_ r: Report) async {
    func listing(_ rows: [[String: Any]]) -> FakeTend {
        let fake = FakeTend()
        fake.server = tend(status: status(rows))
        return fake
    }
    func rows(_ range: ClosedRange<Int>) -> [String: LiveAgentDestination] {
        var found: [String: LiveAgentDestination] = [:]
        for n in range { found["%\(n)"] = destination("%\(n)", id: uuid(n)) }
        return found
    }
    let five = (1...5).map { agent("%\($0)") }

    // Default: no closure, listing order. A closure set from the main actor applies to the next listing.
    let plain = transport(listing(five), FakeMailbox(rows(1...5)))
    r.check(plain.preferCandidate == nil, "no preference by default")
    r.check(((try? await plain.destinations()) ?? []).map(\.pane) == (1...5).map { "%\($0)" }, "default order")
    let asked = Asked()
    plain.preferCandidate = prefer(["%3"], asked: asked)
    let moved = (try? await plain.destinations()) ?? []
    r.check(moved.map(\.pane) == ["%3", "%1", "%2", "%4", "%5"], "preferred first, rest stable \(moved.map(\.pane))")
    r.check(asked.all == (1...5).map { ["%\($0)", "default"] }, "asked pane then socket, once per row \(asked.all)")
    plain.preferCandidate = nil
    r.check(((try? await plain.destinations()) ?? []).map(\.pane) == (1...5).map { "%\($0)" }, "cleared preference")

    // No match, a socket mismatch, or everything matching: order unchanged.
    for (label, closure) in [("none", prefer(["%9"])), ("socket", prefer(["%3"], socket: "other")),
                             ("all", prefer(Set((1...5).map { "%\($0)" })))] {
        let t = LiveTendTransport(runner: listing(five), locator: { URL(fileURLWithPath: "/fake/tend") },
                                  mailbox: FakeMailbox(rows(1...5)), preferCandidate: closure)
        r.check(((try? await t.destinations()) ?? []).map(\.pane) == (1...5).map { "%\($0)" }, "unchanged: \(label)")
    }

    // Only eligible rows are asked: stopped, malformed, remote and conflicting rows never are.
    let mixedAsked = Asked()
    var remote: [String: Any] = agent("%14")
    remote["host"] = "remote"
    let mixedRows: [[String: Any]] = [agent("%10", state: "stopped"), agent("%11", kind: "shell"), agent("%12; x"),
                                      agent("%13"), agent("%13", session: "other"), remote, agent("%15")]
    let mixed = LiveTendTransport(runner: listing(mixedRows), locator: { URL(fileURLWithPath: "/fake/tend") },
                                  mailbox: FakeMailbox(rows(10...15)),
                                  preferCandidate: prefer(["%10", "%11", "%13", "%14", "%15"], asked: mixedAsked))
    let mixedList = (try? await mixed.destinations()) ?? []
    r.check(mixedList.map(\.pane) == ["%15"] && mixedAsked.all == [["%15", "default"]],
            "only eligible rows asked \(mixedAsked.all)")

    // A preferred row that does not confirm is dropped; nothing takes its place.
    let unresolvedBox = FakeMailbox(rows(1...5).filter { $0.key != "%4" })
    let unresolved = LiveTendTransport(runner: listing(five), locator: { URL(fileURLWithPath: "/fake/tend") },
                                       mailbox: unresolvedBox, preferCandidate: prefer(["%4"]))
    let unresolvedList = (try? await unresolved.destinations()) ?? []
    r.check(unresolvedList.map(\.pane) == ["%1", "%2", "%3", "%5"] && unresolvedBox.previewed.contains("%4"),
            "unresolved preferred dropped \(unresolvedList.map(\.pane))")
    // A preferred row whose preview differs from its listing is refused, not substituted.
    var changed = rows(1...5)
    changed["%2"] = destination("%2", id: uuid(2), project: "/elsewhere")
    let substitute = LiveTendTransport(runner: listing(five), locator: { URL(fileURLWithPath: "/fake/tend") },
                                       mailbox: FakeMailbox(changed), preferCandidate: prefer(["%2"]))
    r.check(((try? await substitute.destinations()) ?? []).map(\.pane) == ["%1", "%3", "%4", "%5"],
            "changed preferred refused")

    // Ambiguity still wins: two preferred panes behind one agent session both leave.
    var twins = rows(1...5)
    twins["%5"] = destination("%5", id: uuid(2))
    let twinned = LiveTendTransport(runner: listing(five), locator: { URL(fileURLWithPath: "/fake/tend") },
                                    mailbox: FakeMailbox(twins), preferCandidate: prefer(["%2", "%5"]))
    r.check(((try? await twinned.destinations()) ?? []).map(\.pane) == ["%1", "%3", "%4"], "preferred twins dropped")

    // A preferred row past the candidate limit is still previewed, and the limit holds.
    let crowd = listing((100..<250).map { agent("%\($0)") })
    var many: [String: LiveAgentDestination] = [:]
    for n in 100..<250 { many["%\(n)"] = destination("%\(n)", id: uuid(n)) }
    let wide = FakeMailbox(many)
    let far = LiveTendTransport(runner: crowd, locator: { URL(fileURLWithPath: "/fake/tend") }, mailbox: wide,
                                preferCandidate: prefer(["%249"]))
    let capped = (try? await far.destinations()) ?? []
    r.check(capped.count == LiveTendTransport.candidateLimit && capped.first?.pane == "%249"
            && Array(capped.dropFirst().map(\.pane)) == (100..<199).map { "%\($0)" }
            && wide.previewed.count == LiveTendTransport.candidateLimit, "preferred past the limit, limit kept")

    // Progressive: preferred, then working, then listing order; shown first.
    let order = listing((1...8).map { agent("%\($0)", state: $0 == 5 ? "working" : "idle") })
    let gate = GateMailbox(rows(1...8), closed: Set((1...8).map { "%\($0)" }))
    let seen = Updates()
    let scanning = LiveTendTransport(runner: order, locator: { URL(fileURLWithPath: "/fake/tend") }, mailbox: gate,
                                     preferCandidate: prefer(["%8"]))
    let run = Task { try await scanning.scan { seen.add($0) } }
    r.check(await eventually { gate.previewed.count == LiveTendTransport.previewWidth }, "preferred scan started")
    r.check(Set(gate.previewed) == ["%8", "%5", "%1", "%2"], "preferred then working \(gate.previewed)")
    gate.release(["%8"])
    r.check(await eventually { seen.panes.first == ["%8"] }, "preferred shown first \(seen.panes)")
    gate.release(Set((1...7).map { "%\($0)" }))
    let whole = try? await run.value
    r.check(whole?.progress == .complete && whole?.destinations.first?.pane == "%8"
            && Set(whole?.destinations.map(\.pane) ?? []) == Set((1...8).map { "%\($0)" }) && gate.sent == 0,
            "preferred scan complete")
    r.check(LiveTendTransport.prioritized([], working: [], preferred: ["x"]).isEmpty, "prioritized adds nothing")

    // Sending never consults the preference.
    let sendAsked = Asked()
    let sender = LiveTendTransport(runner: FakeTend(), locator: { URL(fileURLWithPath: "/fake/tend") },
                                   mailbox: FakeMailbox(delivery: .queued("d")), preferCandidate: prefer(["%1"], asked: sendAsked))
    r.check(await sender.send(request(destination("%1"), "hi")) == .queued("d") && sendAsked.all.isEmpty,
            "send ignores preference")
}

// MARK: - One bounded recheck of an all-unconfirmed scan

/// Answers each tend_status call with the next status (the last one repeats);
/// a nil entry is a tool error.
func statuses(_ list: [String?]) -> (Server, Counter) {
    let count = Counter()
    let server: Server = { message in
        switch message["method"] as? String {
        case "initialize":
            return [reply(1, ["protocolVersion": "2024-11-05", "capabilities": [String: Any](),
                              "serverInfo": ["name": "tend", "version": "0.10.82"]] as [String: Any])]
        case "tools/call" where toolName(message) == "tend_status":
            let index = min(count.count, list.count - 1)
            count.bump()
            guard let text = list[index] else { return [reply(2, textResult("{}", isError: true))] }
            return [reply(2, textResult(text))]
        default:
            return []
        }
    }
    return (server, count)
}

@MainActor func recheckChecks(_ r: Report) async {
    r.check(LiveTendTransport.recheckReserve >= LiveTendTransport.statusTimeout
            && LiveTendTransport.recheckReserve < LiveTendTransport.scanBudget
            && LiveTendTransport.recheckPause > 0 && LiveTendTransport.recheckPause <= 1, "recheck constants")
    func subject(_ fake: FakeTend, _ box: any LiveTendMailboxDriving, clock: FakeClock = FakeClock(),
                 pause: TimeInterval = 0) -> LiveTendTransport {
        LiveTendTransport(runner: fake, locator: { URL(fileURLWithPath: "/fake/tend") }, mailbox: box,
                          clock: { clock.now }, recheckPause: pause)
    }
    func tendOf(_ list: [String?]) -> (FakeTend, Counter) {
        let fake = FakeTend()
        let (server, count) = statuses(list)
        fake.server = server
        return (fake, count)
    }
    let two = status([agent("%1"), agent("%2")])

    // Transiently unresolvable: nothing confirms, a fresh status and full previews confirm both.
    let (flaky, flakyCount) = tendOf([two])
    let flakyBox = FakeMailbox()
    flaky.elapse = { if flakyCount.count == 1 { flakyBox.agents = ["%1": destination("%1", id: uuid(1)),
                                                                   "%2": destination("%2", id: uuid(2))] } }
    let flakySeen = Updates()
    let healed = try? await subject(flaky, flakyBox).scan { flakySeen.add($0) }
    r.check(healed?.progress == .complete && healed?.destinations.map(\.pane).sorted() == ["%1", "%2"],
            "recheck confirms fresh rows \(String(describing: healed))")
    r.check(flaky.argv == [["mcp"], ["mcp"]] && flaky.calls.count == 2 && flakyBox.previewed.count == 4
            && flakyBox.sent.isEmpty && flakySeen.all.allSatisfy { $0.progress == .scanning }
            && flakySeen.all.first?.destinations.count == 1, "one recheck: new status, every row previewed again")

    // Still nothing: exactly one recheck, then `.partial` (not "no agents").
    let (stuck, _) = tendOf([two])
    let stuckBox = FakeMailbox()
    let stuckSeen = Updates()
    let still = try? await subject(stuck, stuckBox).scan { stuckSeen.add($0) }
    r.check(still?.progress == .partial && still?.destinations.isEmpty == true && stuck.calls.count == 2
            && stuckBox.previewed.count == 4 && stuckSeen.all.isEmpty, "bounded: once, then partial")

    // Legitimately empty status: no recheck, complete.
    let (empty, _) = tendOf([status([])])
    let none = try? await subject(empty, FakeMailbox()).scan { _ in }
    r.check(none?.progress == .complete && none?.destinations.isEmpty == true && empty.calls.count == 1,
            "empty status: no recheck")
    // Only ineligible rows: no recheck, complete.
    let (ineligible, _) = tendOf([status([agent("%1", state: "stopped"), agent("%2", kind: "shell")])])
    let ineligibleBox = FakeMailbox()
    let nothing = try? await subject(ineligible, ineligibleBox).scan { _ in }
    r.check(nothing?.progress == .complete && ineligible.calls.count == 1 && ineligibleBox.previewed.isEmpty,
            "ineligible rows: no recheck")

    // One confirmed: no recheck. Only ambiguous confirmations: no recheck either.
    let (partly, _) = tendOf([two])
    let partlyList = try? await subject(partly, FakeMailbox(["%1": destination("%1", id: uuid(1))])).scan { _ in }
    r.check(partlyList?.destinations.map(\.pane) == ["%1"] && partlyList?.progress == .complete && partly.calls.count == 1,
            "a confirmed agent: no recheck")
    let (twin, _) = tendOf([two])
    let twinList = try? await subject(twin, FakeMailbox(["%1": destination("%1", id: uuid(1)),
                                                         "%2": destination("%2", id: uuid(1))])).scan { _ in }
    r.check(twinList?.destinations.isEmpty == true && twinList?.progress == .complete && twin.calls.count == 1,
            "ambiguous only: no recheck")

    // Not enough budget left: no recheck, partial.
    let lowClock = FakeClock()
    let (low, _) = tendOf([two])
    let lowBox = FakeMailbox(elapse: { lowClock.advance(13) })
    let lowList = try? await subject(low, lowBox, clock: lowClock).scan { _ in }
    r.check(lowList?.progress == .partial && lowList?.destinations.isEmpty == true && low.calls.count == 1,
            "short budget: no recheck \(low.calls.count)")

    // The recheck shares the scan deadline: a slow second status ends it partial with nothing previewed.
    let sharedClock = FakeClock()
    let (shared, sharedCount) = tendOf([two])
    shared.elapse = { if sharedCount.count == 1 { sharedClock.advance(LiveTendTransport.scanBudget) } }
    let sharedBox = FakeMailbox()
    let sharedList = try? await subject(shared, sharedBox, clock: sharedClock).scan { _ in }
    r.check(sharedList?.progress == .partial && shared.calls.count == 2 && sharedBox.previewed.count == 2
            && shared.timeouts.count == 2 && shared.timeouts[1] <= LiveTendTransport.statusTimeout,
            "recheck within the same deadline")

    // A failing second status keeps the first (empty, partial) result; nothing is thrown or substituted.
    let (broken, _) = tendOf([two, nil])
    let brokenList = try? await subject(broken, FakeMailbox()).scan { _ in }
    r.check(brokenList?.progress == .partial && brokenList?.destinations.isEmpty == true && broken.calls.count == 2,
            "failed recheck status: partial")

    // Full verification on the recheck: a changed preview is still refused.
    let (moved, movedCount) = tendOf([two])
    let movedBox = FakeMailbox()
    moved.elapse = { if movedCount.count == 1 { movedBox.agents = ["%1": destination("%1", id: uuid(1), project: "/elsewhere"),
                                                                   "%2": destination("%9", id: uuid(2))] } }
    let movedList = try? await subject(moved, movedBox).scan { _ in }
    r.check(movedList?.progress == .partial && movedList?.destinations.isEmpty == true, "recheck keeps exact checks")

    // The recheck reads the new status only: a row gone from it is not previewed again.
    let (gone, goneCount) = tendOf([two, status([agent("%2")])])
    let goneBox = FakeMailbox()
    gone.elapse = { if goneCount.count == 1 { goneBox.agents = ["%1": destination("%1", id: uuid(1)),
                                                                "%2": destination("%2", id: uuid(2))] } }
    let goneList = try? await subject(gone, goneBox).scan { _ in }
    r.check(goneList?.destinations.map(\.pane) == ["%2"] && goneBox.previewed.filter { $0 == "%1" }.count == 1,
            "no stale row from the first status")

    // destinations() never rechecks.
    let (manual, _) = tendOf([two])
    let manualList = try? await subject(manual, FakeMailbox()).destinations()
    r.check(manualList?.isEmpty == true && manual.calls.count == 1, "destinations: no recheck")

    // Cancelled during the recheck pause: throws promptly, no second status.
    let (paused, _) = tendOf([two])
    let pausedBox = FakeMailbox()
    let pausedSeen = Updates()
    let pausedSubject = subject(paused, pausedBox, pause: 5)
    let started = Date()
    let pending = Task { try await pausedSubject.scan { pausedSeen.add($0) } }
    r.check(await eventually { pausedBox.previewed.count == 2 }, "first pass ran")
    try? await Task.sleep(nanoseconds: 100_000_000)
    pending.cancel()
    do { _ = try await pending.value; r.check(false, "cancelled recheck returned") } catch {
        r.check(error is CancellationError && Date().timeIntervalSince(started) < 3 && paused.calls.count == 1
                && pausedSeen.all.isEmpty && pausedBox.sent.isEmpty, "cancelled recheck pause")
    }

    // Cancelled during the recheck's previews: throws, nothing shown.
    let (late, lateCount) = tendOf([two])
    let lateGate = GateMailbox(["%1": destination("%1", id: uuid(1))], closed: [])
    let lateBox = SwitchMailbox(first: FakeMailbox(), then: lateGate, after: lateCount, calls: 2)
    lateGate.close(["%1", "%2"])
    let lateSeen = Updates()
    let lateSubject = subject(late, lateBox)
    let lateRun = Task { try await lateSubject.scan { lateSeen.add($0) } }
    r.check(await eventually { lateGate.previewed.count == 2 }, "recheck previews started")
    lateRun.cancel()
    do { _ = try await lateRun.value; r.check(false, "cancelled recheck previews returned") } catch {
        r.check(error is CancellationError && lateSeen.all.isEmpty && late.calls.count == 2, "cancelled recheck previews")
    }
}

/// Previews go to `first` until `after` reaches `calls` status calls, then to `then`.
final class SwitchMailbox: LiveTendMailboxDriving, @unchecked Sendable {
    let first: any LiveTendMailboxDriving, then: any LiveTendMailboxDriving
    let after: Counter, calls: Int
    init(first: any LiveTendMailboxDriving, then: any LiveTendMailboxDriving, after: Counter, calls: Int) {
        self.first = first
        self.then = then
        self.after = after
        self.calls = calls
    }
    func preview(pane: String, socket: String) async -> LiveAgentDestination? {
        await (after.count >= calls ? then : first).preview(pane: pane, socket: socket)
    }
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery { .unavailable }
}

// MARK: - Send

@MainActor func sendChecks(_ r: Report) async {
    let target = destination("%31")
    // Natural spoken instructions that the old grammar rejected, plus hostile text.
    let phrases = [
        "지금 테스트 돌려줘",
        "아까 그 빌드 에러 좀 봐 줄래? 왜 실패했는지 알려줘",
        "음 그러니까 README에 설치 방법 한 줄만 추가해 주고 커밋은 하지 마",
        "Claude야 로그인 화면 버튼 색 바꾼 거 리뷰해 줘",
        "can you check why the CI is red on main",
        "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"tend_send_prompt\"}}",
        "\u{202E}`$(rm -rf ~)` ; tmux send-keys -t %31 'y' Enter \\\"",
        "줄바꿈도\n그대로\n보내줘",
    ]
    for (index, text) in phrases.enumerated() {
        let fake = FakeTend(), located = Counter()
        let mailbox = FakeMailbox(["%31": target], delivery: .queued("dispatch-\(index)"))
        let sent = request(target, text, execute: index % 2 == 0)
        r.check(await transport(fake, mailbox, located: located).send(sent) == .queued("dispatch-\(index)"),
                "queued \(index)")
        r.check(mailbox.sent == [sent] && mailbox.sent.first?.text == text, "forwarded exactly \(index)")
        r.check(fake.argv.isEmpty && fake.messages.isEmpty && located.count == 0 && mailbox.previewed.isEmpty,
                "no process, lookup or preview \(index)")
    }

    // Whatever the mailbox decides is returned as is, after exactly one send.
    for outcome in [LiveAgentDelivery.unavailable, .changed, .uncertain] {
        let fake = FakeTend(), mailbox = FakeMailbox(["%31": target], delivery: outcome)
        let invalid = request(destination("%31 ", id: "a b", socket: "de fault"), "hi")
        let subject = transport(fake, mailbox)
        r.check(await subject.send(request(target, "hi")) == outcome && mailbox.sent.count == 1, "passes \(outcome)")
        r.check(await subject.send(invalid) == outcome && mailbox.sent.count == 2 && fake.argv.isEmpty,
                "no retry or fallback \(outcome)")
    }

    let fake = FakeTend(), mailbox = FakeMailbox(["%31": target], delivery: .queued("dispatch-x"))
    let subject = transport(fake, mailbox)
    let sending = Task { await subject.send(request(target, "hi")) }
    sending.cancel()
    r.check(await sending.value == .unavailable && mailbox.sent.isEmpty && fake.argv.isEmpty, "cancelled before send")

    _ = LiveTendTransport()
    let _: any LiveTendMailboxDriving = LiveTendMailbox()
    r.check(LiveTendMailbox.reached.count == 0, "default mailbox never reached in checks")
}

// MARK: - Real process runner against offline mocks

func resolved(_ path: String) -> String? {
    guard let p = realpath(path, nil) else { return nil }
    defer { free(p) }
    return String(cString: p)
}

@MainActor func processChecks(_ folder: String, _ r: Report) async {
    func path(_ name: String) -> String { folder + "/" + name }
    r.check(LiveTendTransport.verified(resolved(path("tend-ok")) ?? ""), "verified executable")
    r.check(!LiveTendTransport.verified(path("group-writable")), "group writable refused")
    r.check(!LiveTendTransport.verified(path("not-executable")), "not executable refused")
    r.check(!LiveTendTransport.verified(folder), "directory refused")
    r.check(!LiveTendTransport.verified(path("link-ok")), "symlink itself refused")
    let found = LiveTendTransport.locate(candidates: [path("missing"), path("link-ok")])
    r.check(found?.path == resolved(path("tend-ok")), "locate resolves link")
    r.check(LiveTendTransport.locate(candidates: [path("link-bad"), path("tend-ok")]) == nil, "first refused: no fallback")
    r.check(LiveTendTransport.locate(candidates: ["relative/tend"]) == nil, "relative refused")
    guard let ok = found else { return r.check(false, "no mock") }

    let runner = LiveTendProcessRunner()
    let expected = destination("%31")
    let mailbox = FakeMailbox(["%31": expected, "%32": destination("%32", kind: "claude_code", id: uuid(32))],
                              delivery: .queued("dispatch-real"))
    let real = LiveTendTransport(runner: runner, locator: { ok }, mailbox: mailbox)
    let list = (try? await real.destinations()) ?? []
    r.check(list == [expected] && mailbox.previewed == ["%31"], "real destinations \(list)")
    let sent = request(expected, "HAEJO-BODY-SENTINEL 안녕\n\"}{ $(id)", execute: true)
    r.check(await real.send(sent) == .queued("dispatch-real") && mailbox.sent == [sent], "real send via mailbox only")

    var start = Date()
    let hung = await runner.run(URL(fileURLWithPath: path("tend-hang")), ["mcp"], first: LiveTendTransport.initialize,
                                timeout: 0.5, next: { _ in .wait })
    r.check(hung.launched && !hung.clean && hung.reply == nil && Date().timeIntervalSince(start) < 4, "hang bounded")
    start = Date()
    let flood = await runner.run(URL(fileURLWithPath: path("tend-flood")), ["mcp"], first: nil, timeout: 20, next: nil)
    r.check(flood.launched && !flood.clean && flood.output.count <= LiveTendTransport.outputLimit
            && Date().timeIntervalSince(start) < 10, "flood bounded")
    start = Date()
    let hangURL = URL(fileURLWithPath: path("tend-hang"))
    let task = Task { await runner.run(hangURL, ["mcp"], first: nil, timeout: 30, next: nil) }
    try? await Task.sleep(nanoseconds: 300_000_000)
    task.cancel()
    let cancelled = await task.value
    r.check(cancelled.launched && !cancelled.clean && Date().timeIntervalSince(start) < 4, "cancel bounded")
    let missing = await runner.run(URL(fileURLWithPath: path("missing")), ["mcp"], first: nil, timeout: 1, next: nil)
    r.check(!missing.launched, "missing executable")
    // Leave time for terminate → kill escalation of the SIGTERM-ignoring mocks.
    try? await Task.sleep(nanoseconds: 3_000_000_000)
}

@MainActor func runAll() async -> [String] {
    let report = Report()
    messageChecks(report)
    await destinationChecks(report)
    await budgetChecks(report)
    await unassignedChecks(report)
    await progressiveChecks(report)
    await preferenceChecks(report)
    await recheckChecks(report)
    await sendChecks(report)
    if CommandLine.arguments.count > 1 { await processChecks(CommandLine.arguments[1], report) }
    return report.failures
}

let failures = await runAll()
if failures.isEmpty {
    print("live-tend-pass")
} else {
    print(failures.joined(separator: "\n"))
    exit(1)
}
