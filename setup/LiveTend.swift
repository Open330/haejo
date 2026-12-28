// Haejo Live → Tend. Lists reachable primary Codex / Claude Code sessions and
// hands one reviewed request for one of them to LiveTendMailbox.
//
// Discovery launches the user's own `tend mcp` once (JSON-RPC over the child's
// private stdin/stdout: initialize, then tend_status metadata), then confirms
// each listed pane read-only through LiveTendMailbox.preview, at most
// `previewWidth` at a time. Unassigned (GUI/headless) rows may omit their
// session; only an exact preview supplies it. destinations() returns the whole
// list or nothing within refreshBudget; scan() (what the agent panel uses) shows
// each confirmed, unambiguous agent as it arrives, working rows first, within
// the longer scanBudget. preferCandidate (ordering only) may move the rows it
// matches ahead; it never adds, confirms or selects one. A scan whose listed
// rows all failed to confirm reads a fresh status once more inside the same
// budget, and an empty list left that way is `.partial`, not "no agents".
// Sending is one LiveTendMailbox.send call: no process, no model, no retry
// and no fallback.
//
// No shell, tty or terminal input. The child runs from `/` with a fixed minimal
// environment, is bounded in time and output, and is terminated (then killed)
// when it overstays.
import Darwin
import Foundation

/// The Tend operator mailbox: read-only previews and the one reviewed send.
protocol LiveTendMailboxDriving: Sendable {
    func preview(pane: String, socket: String) async -> LiveAgentDestination?
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery
}

extension LiveTendMailbox: LiveTendMailboxDriving {}

enum LiveTendStep: Equatable, Sendable { case wait, write(Data), done }

/// What one child run produced.
struct LiveTendRun: Equatable, Sendable {
    var launched = false
    /// stdin writes attempted; the first message counts as one.
    var writes = 0
    /// The stdout line that ended the conversation.
    var reply: Data?
    /// All stdout, kept only when there is no conversation.
    var output = Data()
    /// Exit status when the child exited by itself.
    var status: Int32?
    /// Exited by itself: no timeout, overflow or cancellation.
    var clean = false
}

/// Runs one bounded child. `next` sees each stdout line and may answer on
/// stdin or end the conversation. Injected for tests.
protocol LiveTendRunning: Sendable {
    func run(_ executable: URL, _ arguments: [String], first: Data?, timeout: TimeInterval,
             next: (@Sendable (Data) -> LiveTendStep)?) async -> LiveTendRun
}

enum LiveTendError: Error { case unavailable }

actor LiveTendTransport: LiveAgentTransport {
    static let outputLimit = 1 << 20
    static let scanLimit = 1024
    static let candidateLimit = 100
    static let previewWidth = 4
    /// One whole refresh (status call plus every preview) gets this much
    /// monotonic time. Past it no new preview starts and the refresh is
    /// unavailable: an incomplete list is never shown.
    static let refreshBudget: TimeInterval = 8
    /// The status call's own cap, further limited to what the budget has left.
    static let statusTimeout: TimeInterval = 5
    /// A progressive scan (status call plus previews) gets this much monotonic
    /// time; agents are shown as they are confirmed, so it may be longer than
    /// refreshBudget. Past it no preview starts, those in flight are cancelled
    /// and the scan ends `.partial`.
    static let scanBudget: TimeInterval = 32
    /// A progressive scan whose eligible rows all failed to confirm (none
    /// confirmed at all, every preview answered) may read a fresh status and
    /// preview it once more, after this pause, inside the same scan deadline.
    static let recheckPause: TimeInterval = 0.5
    /// ...and only while at least this much of the scan budget is left.
    static let recheckReserve: TimeInterval = 8
    static let kinds: Set<String> = ["codex", "claude_code"]
    static let states: Set<String> = ["idle", "working"]

    /// `session` is nil only for an unassigned row listed without one; its
    /// preview must then supply it.
    struct Candidate: Equatable, Sendable {
        let pane, kind, socket: String
        let session: String?
        let project: String
    }

    private let runner: any LiveTendRunning
    private let locator: @Sendable () -> URL?
    private let mailbox: any LiveTendMailboxDriving
    private let clock: @Sendable () -> TimeInterval
    private let budget: TimeInterval
    private let scanTime: TimeInterval
    private let pause: TimeInterval
    private let preference = Preference()

    /// Ordering only: `(pane, socket)` of an eligible listed row; true moves
    /// it ahead of the others (stable). Never adds, keeps, confirms or selects
    /// a row; nil (the default) keeps listing order.
    nonisolated var preferCandidate: (@Sendable (String, String) -> Bool)? {
        get { preference.value }
        set { preference.value = newValue }
    }

    /// `clock` (monotonic seconds), `budget`, `scanBudget` and `recheckPause` are injected only by tests.
    init(runner: any LiveTendRunning = LiveTendProcessRunner(),
         locator: @escaping @Sendable () -> URL? = { LiveTendTransport.locate() },
         mailbox: any LiveTendMailboxDriving = LiveTendMailbox(),
         clock: @escaping @Sendable () -> TimeInterval = { LiveTendTransport.monotonic() },
         budget: TimeInterval = LiveTendTransport.refreshBudget,
         scanBudget: TimeInterval = LiveTendTransport.scanBudget,
         recheckPause: TimeInterval = LiveTendTransport.recheckPause,
         preferCandidate: (@Sendable (String, String) -> Bool)? = nil) {
        self.runner = runner
        self.locator = locator
        self.mailbox = mailbox
        self.clock = clock
        self.budget = budget
        self.scanTime = scanBudget
        self.pause = recheckPause
        preference.value = preferCandidate
    }

    /// A fresh list every time: nothing is cached between calls. The whole
    /// refresh is bounded by `budget`; exhausting it throws, never a partial list.
    func destinations() async throws -> [LiveAgentDestination] {
        try Task.checkCancellation()
        let deadline = Deadline(clock: clock, end: clock() + budget)
        let listing = try await listed(deadline)
        let found = await Self.previews(listing.candidates, mailbox: mailbox, deadline: deadline)
        try Task.checkCancellation()
        guard let found else { throw LiveTendError.unavailable }
        return Self.unambiguous(found)
    }

    /// What one status call lists: strict candidates (preferred first, then
    /// listing order), and the keys of those Tend reports as working and of
    /// those preferCandidate matched.
    typealias Listing = (candidates: [Candidate], working: Set<String>, preferred: Set<String>)

    /// The one tend_status call both listings share: strict candidate rows in
    /// listing order, plus which of them Tend reports as working. Throws (and
    /// so shows nothing) when there is no usable status within the deadline.
    private func listed(_ deadline: Deadline) async throws -> Listing {
        guard let tend = locator(), let first = Self.initialize,
              let call = Self.call("tend_status", ["include_capture": false]) else { throw LiveTendError.unavailable }
        guard !deadline.exhausted else { throw LiveTendError.unavailable }
        let run = await runner.run(tend, ["mcp"], first: first, timeout: min(Self.statusTimeout, deadline.remaining),
                                   next: Self.conversation(call: call))
        try Task.checkCancellation()
        guard !deadline.exhausted else { throw LiveTendError.unavailable }
        guard let status = Self.toolResult(run), let agents = status["agents"] as? [Any] else { throw LiveTendError.unavailable }
        // GUI/headless agents Tend has not mapped to a CLI session come back here.
        let other = status["unassigned_agents"]
        guard other == nil || other is [Any] else { throw LiveTendError.unavailable }
        let unassigned = other as? [Any] ?? []
        let prefer = preferCandidate
        var preferred = Set<String>()
        let found = Self.candidates(agents, unassigned: unassigned) { c in
            guard let prefer, prefer(c.pane, c.socket) else { return false }
            preferred.insert(Self.key(c))
            return true
        }
        return (found, Self.working(agents, unassigned: unassigned), preferred)
    }

    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {
        guard !Task.isCancelled else { return .unavailable }
        return await mailbox.send(request)
    }
}

extension LiveTendTransport.Candidate {
    init(_ d: LiveAgentDestination) {
        self.init(pane: d.pane, kind: d.kind, socket: d.socket, session: d.session, project: d.project)
    }

    init(_ c: Self, session: String) {
        self.init(pane: c.pane, kind: c.kind, socket: c.socket, session: session, project: c.project)
    }
}

// MARK: - Refresh budget

extension LiveTendTransport {
    /// The end of one refresh's budget on an injected monotonic clock.
    struct Deadline: Sendable {
        let clock: @Sendable () -> TimeInterval
        let end: TimeInterval
        var remaining: TimeInterval { max(0, end - clock()) }
        var exhausted: Bool { clock() >= end }
    }

    /// preferCandidate's storage: set from any isolation, read once per status call.
    final class Preference: @unchecked Sendable {
        private let lock = NSLock()
        private var stored: (@Sendable (String, String) -> Bool)?
        var value: (@Sendable (String, String) -> Bool)? {
            get { lock.withLock { stored } }
            set { lock.withLock { stored = newValue } }
        }
    }

    /// Monotonic seconds (keeps counting across sleep; ignores wall-clock changes).
    static func monotonic() -> TimeInterval {
        TimeInterval(clock_gettime_nsec_np(CLOCK_MONOTONIC)) / 1_000_000_000
    }
}

// MARK: - Discovery

extension LiveTendTransport {
    /// socket + NUL + pane: one listed row (not an identity; ordering and dedup only).
    static func key(_ c: Candidate) -> String { c.socket + "\u{0}" + c.pane }

    /// Valid idle or working rows in listing order (assigned, then unassigned),
    /// at most candidateLimit. A pane listed twice with different details is
    /// ambiguous and dropped. Rows `prefer` matches (asked once per surviving
    /// row) move ahead, both groups keeping their order, before the limit
    /// applies; without a match the order is unchanged.
    static func candidates(_ agents: [Any], unassigned: [Any] = [],
                           prefer: (Candidate) -> Bool = { _ in false }) -> [Candidate] {
        var found: [Candidate] = [], seen: [String: Candidate] = [:], conflicted = Set<String>()
        let rows: [(Any, Bool)] = agents.prefix(scanLimit).map { ($0, true) }
            + unassigned.prefix(max(0, scanLimit - agents.count)).map { ($0, false) }
        for (row, assigned) in rows {
            guard let agent = row as? [String: Any], let candidate = Self.candidate(agent, assigned: assigned) else { continue }
            let key = candidate.socket + "\u{0}" + candidate.pane
            if let earlier = seen[key] {
                if earlier != candidate { conflicted.insert(key) }
                continue
            }
            seen[key] = candidate
            found.append(candidate)
        }
        let kept = found.filter { !conflicted.contains($0.socket + "\u{0}" + $0.pane) }
        var first: [Candidate] = [], rest: [Candidate] = []
        for c in kept { if prefer(c) { first.append(c) } else { rest.append(c) } }
        return Array((first + rest).prefix(candidateLimit))
    }

    /// Tend's `host` names the pane backend kind (`tmux` for a local tmux pane,
    /// per pane_id_host_kind), not a network host. `local` stays accepted for
    /// older listings. Anything else (another backend, a remote name, null,
    /// non-text) is refused, so no remote agent can be claimed.
    static let localHosts: Set<String> = ["tmux", "local"]

    static func localHost(_ value: Any?) -> Bool {
        guard let value else { return true }
        guard let text = value as? String else { return false }
        return localHosts.contains(text)
    }

    /// One strict row, on a local tmux host (or no host listed). An assigned
    /// row must list its session. An unassigned row may omit the key
    /// entirely; null or non-text is refused.
    static func candidate(_ agent: [String: Any], assigned: Bool) -> Candidate? {
        guard agent["error"] == nil || agent["error"] is NSNull,
              localHost(agent["host"]),
              let state = agent["state"] as? String, states.contains(state),
              let kind = agent["kind"] as? String, let pane = agent["pane"] as? String,
              let socket = agent["socket"] as? String, let cwd = agent["cwd"] as? String else { return nil }
        let listed = agent["session"]
        let session: String?
        if listed == nil, !assigned {
            session = nil
        } else {
            guard let text = listed as? String else { return nil }
            session = text
        }
        let c = Candidate(pane: pane, kind: kind, socket: socket, session: session, project: cwd)
        return valid(c) ? c : nil
    }

    /// Every candidate the mailbox confirms, in listing order, with at most
    /// previewWidth previews in flight. Stops starting new ones on cancellation.
    /// nil when the deadline passes before every preview has answered: the
    /// deadline is checked before each new preview and at each result, and
    /// the rest are then cancelled. A preview already in flight is not
    /// preempted; it ends by cancellation or its own connection deadline.
    static func previews(_ candidates: [Candidate], mailbox: any LiveTendMailboxDriving,
                         deadline: Deadline) async -> [LiveAgentDestination]? {
        let results = await withTaskGroup(of: (Int, LiveAgentDestination?).self,
                                          returning: [LiveAgentDestination?]?.self) { group in
            var found = [LiveAgentDestination?](repeating: nil, count: candidates.count)
            var exhausted = false
            for (index, candidate) in candidates.enumerated() {
                if index >= previewWidth, let item = await group.next() {
                    found[item.0] = item.1
                    if deadline.exhausted { exhausted = true }
                }
                if exhausted || deadline.exhausted {
                    exhausted = true
                    break
                }
                if Task.isCancelled { break }
                group.addTask { (index, await confirmed(candidate, mailbox)) }
            }
            if exhausted { group.cancelAll() }
            while !exhausted, let item = await group.next() {
                found[item.0] = item.1
                if deadline.exhausted {
                    exhausted = true
                    group.cancelAll()
                }
            }
            // Cancelled children still finish before the group returns.
            for await _ in group {}
            return exhausted ? nil : found
        }
        return results.map { $0.compactMap { $0 } }
    }

    /// The previewed agent, only when it is the listed one with a session UUID.
    /// A row listed without a session takes the preview's, which must be valid
    /// while every listed value still matches exactly.
    /// The mailbox itself refuses non-primary, draining or stopped agents.
    static func confirmed(_ c: Candidate, _ mailbox: any LiveTendMailboxDriving) async -> LiveAgentDestination? {
        guard !Task.isCancelled, let d = await mailbox.preview(pane: c.pane, socket: c.socket),
              Candidate(d) == c || (c.session == nil && valid(Candidate(d)) && Candidate(d) == Candidate(c, session: d.session)),
              UUID(uuidString: d.agentSessionID) != nil else { return nil }
        return d
    }

    /// Drops every destination whose agent session also appears behind another pane.
    static func unambiguous(_ found: [LiveAgentDestination]) -> [LiveAgentDestination] {
        var count: [UUID: Int] = [:]
        for d in found { if let id = UUID(uuidString: d.agentSessionID) { count[id, default: 0] += 1 } }
        return found.filter { d in UUID(uuidString: d.agentSessionID).map { count[$0] == 1 } ?? false }
    }
}

// MARK: - Progressive scan

extension LiveTendTransport: LiveAgentProgressiveTransport {
    /// The same status call, filters, candidate limit, preview width and exact
    /// preview checks as destinations(), but each newly confirmed agent is
    /// shown at once instead of after the whole list. Bounded by `scanBudget`.
    /// Throws, before any update, when the status call fails; throws
    /// CancellationError when cancelled.
    ///
    /// When the status listed eligible rows, every preview answered and not
    /// one confirmed, the scan reads one fresh status after recheckPause and
    /// previews that (same deadline, same checks, nothing carried over), but
    /// only once and only with recheckReserve of the budget left. An empty
    /// list with an unconfirmed eligible row ends `.partial`, never `.complete`
    /// ("no agents"): the roster is not known to be empty.
    func scan(_ update: @escaping @Sendable (LiveAgentScan) async -> Void) async throws -> LiveAgentScan {
        try Task.checkCancellation()
        let deadline = Deadline(clock: clock, end: clock() + scanTime)
        let listing = try await listed(deadline)
        let result = await Self.stream(Self.prioritized(listing.candidates, working: listing.working,
                                                        preferred: listing.preferred),
                                       mailbox: mailbox, deadline: deadline, update: update)
        try Task.checkCancellation()
        guard let result else { throw CancellationError() }
        var outcome = result
        if Self.recheckable(listing.candidates, outcome), deadline.remaining >= Self.recheckReserve {
            if pause > 0 { try await Task.sleep(nanoseconds: UInt64(pause * 1_000_000_000)) }
            if let again = try await relisted(deadline) {
                let second = await Self.stream(Self.prioritized(again.candidates, working: again.working,
                                                                preferred: again.preferred),
                                               mailbox: mailbox, deadline: deadline, update: update)
                try Task.checkCancellation()
                guard let second else { throw CancellationError() }
                outcome = second
            }
        }
        let known = outcome.complete && !(outcome.found.isEmpty && outcome.unconfirmed > 0)
        return LiveAgentScan(destinations: outcome.found, progress: known ? .complete : .partial)
    }

    /// The recheck's fresh status: nil (keep the first result) when it cannot
    /// be read in time or the budget left is too short; cancellation throws.
    private func relisted(_ deadline: Deadline) async throws -> Listing? {
        try Task.checkCancellation()
        guard deadline.remaining >= Self.recheckReserve else { return nil }
        do { return try await listed(deadline) } catch is CancellationError { throw CancellationError() } catch {
            try Task.checkCancellation()
            return nil
        }
    }
}

extension LiveTendTransport {
    /// socket + NUL + pane of every row Tend lists as working (not an identity:
    /// it only orders previews).
    static func working(_ agents: [Any], unassigned: [Any] = []) -> Set<String> {
        var found = Set<String>()
        let rows = Array(agents.prefix(scanLimit)) + Array(unassigned.prefix(max(0, scanLimit - agents.count)))
        for row in rows {
            guard let agent = row as? [String: Any], agent["state"] as? String == "working",
                  let socket = agent["socket"] as? String, let pane = agent["pane"] as? String else { continue }
            found.insert(socket + "\u{0}" + pane)
        }
        return found
    }

    /// Preferred rows first, then working rows, each group in listing order:
    /// the agents most likely wanted are previewed (and shown) first. Nothing
    /// is added or dropped.
    static func prioritized(_ candidates: [Candidate], working: Set<String>,
                            preferred: Set<String> = []) -> [Candidate] {
        let first = candidates.filter { preferred.contains(key($0)) }
        let others = candidates.filter { !preferred.contains(key($0)) }
        let busy = others.filter { working.contains($0.socket + "\u{0}" + $0.pane) }
        return first + busy + others.filter { !working.contains($0.socket + "\u{0}" + $0.pane) }
    }

    /// What a progressive stream ends with: its last snapshot, whether every
    /// candidate answered in time, how many previews confirmed an agent
    /// (ambiguous ones included) and how many answered without one.
    typealias Streamed = (found: [LiveAgentDestination], complete: Bool, confirmed: Int, unconfirmed: Int)

    /// Whether a finished stream may be rechecked once: eligible rows were
    /// listed, every one answered, none confirmed and so nothing was shown.
    static func recheckable(_ candidates: [Candidate], _ result: Streamed) -> Bool {
        !candidates.isEmpty && result.complete && result.confirmed == 0 && result.unconfirmed > 0 && result.found.isEmpty
    }

    /// Previews `candidates` in order with at most previewWidth in flight and
    /// hands `update` every changed snapshot of what has been confirmed so far:
    /// unambiguous() over all confirmations in arrival order, so a row shown
    /// earlier disappears (with its twin) once another pane turns out to hold
    /// the same agent session. Rows already shown keep their order. Past the
    /// deadline no preview starts, those in flight are cancelled and later
    /// answers are dropped. nil when cancelled.
    static func stream(_ candidates: [Candidate], mailbox: any LiveTendMailboxDriving, deadline: Deadline,
                       update: @escaping @Sendable (LiveAgentScan) async -> Void) async -> Streamed? {
        await withTaskGroup(of: LiveAgentDestination?.self, returning: Streamed?.self) { group in
            var answers: [LiveAgentDestination] = [], shown: [LiveAgentDestination] = []
            var next = 0, running = 0, exhausted = false, missed = 0
            while !Task.isCancelled {
                while next < candidates.count, running < previewWidth {
                    if deadline.exhausted { exhausted = true; break }
                    let candidate = candidates[next]
                    next += 1
                    running += 1
                    group.addTask { await confirmed(candidate, mailbox) }
                }
                if exhausted || running == 0 { break }
                guard let answer = await group.next() else { break }
                running -= 1
                if deadline.exhausted { exhausted = true; break }
                guard let item = answer, !Task.isCancelled else {
                    missed += 1
                    continue
                }
                answers.append(item)
                let snapshot = unambiguous(answers)
                if snapshot != shown {
                    shown = snapshot
                    await update(LiveAgentScan(destinations: snapshot, progress: .scanning))
                }
            }
            group.cancelAll()
            // Cancelled children still finish before the group returns.
            for await _ in group {}
            if Task.isCancelled { return nil }
            return (found: shown, complete: !exhausted && next == candidates.count && running == 0,
                    confirmed: answers.count, unconfirmed: missed)
        }
    }
}

// MARK: - Messages and validation (pure)

extension LiveTendTransport {
    static let initialize = line(["jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": ["protocolVersion": "2024-11-05", "capabilities": [String: Any](),
                                             "clientInfo": ["name": "Haejo", "version": "1"]] as [String: Any]])
    static let initialized = line(["jsonrpc": "2.0", "method": "notifications/initialized"])

    static func call(_ name: String, _ arguments: [String: Any]) -> Data? {
        line(["jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": ["name": name, "arguments": arguments] as [String: Any]])
    }

    static func line(_ object: [String: Any]) -> Data? {
        guard JSONSerialization.isValidJSONObject(object),
              var data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys, .withoutEscapingSlashes]),
              !data.contains(0x0A), data.count < outputLimit else { return nil }
        data.append(0x0A)
        return data
    }

    /// MCP client side: after tend's initialize reply, send `initialized` and
    /// the one tool call together; the id 2 reply ends the conversation.
    static func conversation(call: Data) -> @Sendable (Data) -> LiveTendStep {
        let after = (initialized ?? Data()) + call
        return { line in
            guard let message = object(line), message["method"] == nil else { return .wait }
            switch number(message["id"]) {
            case 1: return started(message) ? .write(after) : .done
            case 2: return .done
            default: return .wait
            }
        }
    }

    static func started(_ message: [String: Any]) -> Bool {
        guard message["error"] == nil, let result = message["result"] as? [String: Any],
              result["protocolVersion"] is String, let server = result["serverInfo"] as? [String: Any] else { return false }
        return server["name"] as? String == "tend"
    }

    /// The JSON object inside a successful id 2 tool reply's first text block.
    static func toolResult(_ run: LiveTendRun) -> [String: Any]? {
        guard let reply = run.reply, let message = object(reply), number(message["id"]) == 2, message["error"] == nil,
              let result = message["result"] as? [String: Any],
              result["isError"] == nil || bool(result["isError"]) == false,
              let content = result["content"] as? [Any], let first = content.first as? [String: Any],
              first["type"] as? String == "text", let text = first["text"] as? String else { return nil }
        return object(Data(text.utf8))
    }

    static func valid(_ c: Candidate) -> Bool {
        kinds.contains(c.kind) && pane(c.pane) && ascii(c.socket, limit: 255, allowing: "._/-")
            && (c.session.map { plain($0, limit: 128) } ?? true) && c.project.hasPrefix("/") && plain(c.project, limit: 1024)
    }

    static func pane(_ s: String) -> Bool {
        s.utf8.first == 0x25 && (2...10).contains(s.utf8.count) && s.utf8.dropFirst().allSatisfy { (0x30...0x39).contains($0) }
    }

    static func ascii(_ s: String, limit: Int, allowing extra: String) -> Bool {
        let allowed = Set(extra.utf8)
        return (1...limit).contains(s.utf8.count) && s.utf8.allSatisfy { b in
            (0x30...0x39).contains(b) || (0x41...0x5A).contains(b) || (0x61...0x7A).contains(b) || allowed.contains(b)
        }
    }

    /// Displayable: no controls, format/bidi characters, separators or padding.
    static func plain(_ s: String, limit: Int) -> Bool {
        guard !s.isEmpty, s.utf8.count <= limit, s.trimmingCharacters(in: .whitespacesAndNewlines) == s else { return false }
        return s.unicodeScalars.allSatisfy { scalar in
            switch scalar.properties.generalCategory {
            case .control, .format, .lineSeparator, .paragraphSeparator, .privateUse, .surrogate, .unassigned: return false
            default: return true
            }
        }
    }

    static func object(_ data: Data) -> [String: Any]? {
        guard data.count <= outputLimit else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }

    static func number(_ value: Any?) -> Int? {
        guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        return Int(exactly: n.doubleValue)
    }

    static func bool(_ value: Any?) -> Bool? {
        guard let n = value as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID() else { return nil }
        return n.boolValue
    }
}

// MARK: - Locating the CLI

extension LiveTendTransport {
    /// Fixed locations only; never PATH or configuration.
    static func locate() -> URL? {
        guard let home = LiveTendProcessRunner.account()?.home else { return nil }
        return locate(candidates: [home + "/.local/bin/tend", "/opt/homebrew/bin/tend", "/usr/local/bin/tend"])
    }

    /// The first candidate that exists decides: its resolved file must pass
    /// `verified`, or nothing is used (no fallback past a refused file).
    static func locate(candidates: [String]) -> URL? {
        for candidate in candidates where candidate.hasPrefix("/") {
            guard let resolved = realpath(candidate, nil) else { continue }
            let path = String(cString: resolved)
            free(resolved)
            return verified(path) ? URL(fileURLWithPath: path) : nil
        }
        return nil
    }

    /// A regular executable owned by the user or root, not group/other writable.
    static func verified(_ path: String) -> Bool {
        var info = stat()
        guard path.hasPrefix("/"), lstat(path, &info) == 0 else { return false }
        return info.st_mode & S_IFMT == S_IFREG && (info.st_uid == getuid() || info.st_uid == 0)
            && info.st_mode & (S_IWGRP | S_IWOTH) == 0 && info.st_mode & S_IXUSR != 0 && access(path, X_OK) == 0
    }
}

// MARK: - Process runner

struct LiveTendProcessRunner: LiveTendRunning {
    static let path = "/usr/bin:/bin:/usr/sbin:/sbin"

    /// Home and user name from the account database, not the environment.
    static func account() -> (home: String, user: String)? {
        let size = 16 * 1024
        let buffer = UnsafeMutablePointer<CChar>.allocate(capacity: size)
        defer { buffer.deallocate() }
        var entry = passwd()
        var found: UnsafeMutablePointer<passwd>?
        guard getpwuid_r(getuid(), &entry, buffer, size, &found) == 0, found != nil,
              let dir = entry.pw_dir, let name = entry.pw_name else { return nil }
        let home = String(cString: dir), user = String(cString: name)
        guard home.hasPrefix("/"), home.count > 1, !user.isEmpty else { return nil }
        return (home, user)
    }

    func run(_ executable: URL, _ arguments: [String], first: Data?, timeout: TimeInterval,
             next: (@Sendable (Data) -> LiveTendStep)?) async -> LiveTendRun {
        guard let account = Self.account() else { return LiveTendRun() }
        let environment = ["HOME": account.home, "USER": account.user, "PATH": Self.path, "LANG": "en_US.UTF-8"]
        let job = LiveTendJob(next: next)
        return await withTaskCancellationHandler {
            await withCheckedContinuation { (done: CheckedContinuation<LiveTendRun, Never>) in
                job.start(executable, arguments, environment, first, timeout) { done.resume(returning: $0) }
            }
        } onCancel: {
            job.cancel()
        }
    }
}

/// One child. All state lives on `queue`; stdin writes go through `writer`
/// so a child that stops reading cannot stall the state queue. The process and
/// its handlers keep the job alive until the child has exited and been reaped,
/// even when the result was decided earlier.
private final class LiveTendJob: @unchecked Sendable {
    private let queue = DispatchQueue(label: "haejo.live.tend")
    private let writer = DispatchQueue(label: "haejo.live.tend.input")
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let next: (@Sendable (Data) -> LiveTendStep)?
    private var completion: (@Sendable (LiveTendRun) -> Void)?
    private var result = LiveTendRun()
    private var buffer = Data()
    private var received = 0
    private var cancelled = false, launched = false, finished = false, exited = false, eof = false
    private var inputClosed = false  // writer queue only

    init(next: (@Sendable (Data) -> LiveTendStep)?) { self.next = next }

    func start(_ executable: URL, _ arguments: [String], _ environment: [String: String], _ first: Data?,
               _ timeout: TimeInterval, _ completion: @escaping @Sendable (LiveTendRun) -> Void) {
        queue.async { [self] in
            self.completion = completion
            guard !cancelled else { return finish() }
            process.executableURL = executable
            process.arguments = arguments
            process.environment = environment
            process.currentDirectoryURL = URL(fileURLWithPath: "/", isDirectory: true)
            process.standardInput = input
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
            output.fileHandleForReading.readabilityHandler = { [self] handle in
                let data = handle.availableData
                if data.isEmpty { handle.readabilityHandler = nil }
                queue.async { self.receive(data) }
            }
            process.terminationHandler = { [self] child in
                let status: Int32? = child.terminationReason == .exit ? child.terminationStatus : nil
                queue.async { self.ended(status) }
            }
            do { try process.run() } catch {
                teardown()
                closeInput()
                return finish()
            }
            launched = true
            result.launched = true
            if let first { write(first) } else { closeInput() }
            queue.asyncAfter(deadline: .now() + timeout) { self.stop() }
        }
    }

    func cancel() {
        queue.async { [self] in
            cancelled = true
            if launched { stop() }
        }
    }

    private func receive(_ data: Data) {
        guard !finished else { return }
        if data.isEmpty {
            eof = true
            return settle()
        }
        received += data.count
        guard received <= LiveTendTransport.outputLimit else { return stop() }
        guard let next else { return result.output.append(data) }
        buffer.append(data)
        while let end = buffer.firstIndex(of: 0x0A) {
            let line = Data(buffer[buffer.startIndex..<end])
            buffer.removeSubrange(buffer.startIndex...end)
            switch next(line) {
            case .wait: continue
            case .write(let answer): write(answer)
            case .done:
                result.reply = line
                closeInput()
                terminate(after: 1)
                return finish()
            }
        }
    }

    private func ended(_ status: Int32?) {
        exited = true
        guard !finished else { return teardown() }
        result.status = status
        if eof { return settle() }
        // A descendant may hold stdout open; do not wait on it.
        queue.asyncAfter(deadline: .now() + 0.5) { [self] in
            eof = true
            settle()
        }
    }

    private func settle() {
        guard exited, eof, !finished else { return }
        result.clean = true
        finish()
    }

    /// Timeout, overflow or cancellation: the result is decided now.
    private func stop() {
        guard !finished else { return }
        closeInput()
        terminate(after: 0)
        finish()
    }

    private func terminate(after delay: TimeInterval) {
        queue.asyncAfter(deadline: .now() + delay) { [self] in
            guard launched, !exited else { return }
            process.terminate()
            queue.asyncAfter(deadline: .now() + 1) { [self] in
                if !exited, process.isRunning { _ = kill(process.processIdentifier, SIGKILL) }
            }
        }
    }

    private func finish() {
        guard !finished else { return }
        finished = true
        if exited || !launched { teardown() }
        let done = completion
        completion = nil
        done?(result)
    }

    private func teardown() {
        output.fileHandleForReading.readabilityHandler = nil
        process.terminationHandler = nil
    }

    private func write(_ data: Data) {
        result.writes += 1
        let fd = input.fileHandleForWriting.fileDescriptor
        writer.async { [self] in
            guard !inputClosed else { return }
            data.withUnsafeBytes { raw in
                guard let base = raw.baseAddress else { return }
                var offset = 0
                while offset < raw.count {
                    let n = Darwin.write(fd, base + offset, raw.count - offset)
                    if n > 0 { offset += n } else if n < 0, errno == EINTR { continue } else { return }
                }
            }
        }
    }

    private func closeInput() {
        writer.async { [self] in
            guard !inputClosed else { return }
            inputClosed = true
            try? input.fileHandleForWriting.close()
        }
    }
}
