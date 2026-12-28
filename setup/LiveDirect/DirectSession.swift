import Foundation

/// Main actor owns the session. A lookup never authorizes a write.
struct DirectSession<T: Equatable> {
    // An approved AX request may already have reached its destination.
    // Cancelling, starting dictation or parsing a stop never retracts it.
    private(set) var releasedForExecution = false
    private(set) var focusRequested = false

    private(set) var scrollRequested = false
    mutating func markScrollRequest() { scrollRequested = true }
    mutating func markFocusRequest() { focusRequested = true }

    func notice(_ message: String) -> String {
        guard !releasedForExecution else { return message }
        return message + (scrollRequested ? " 화면이 스크롤됐을 수 있습니다." : "")
            + (focusRequested ? " 초점이 이미 이동했을 수 있습니다. 입력 위치를 확인하세요." : "")
    }

    private(set) var checkingResult = false

    mutating func beginVerification() { checkingResult = releasedForExecution }
    var interruptionNotice: String? { checkingResult ? Self.sentNotice : nil }

    static var sentNotice: String { "이미 보낸 요청은 취소되지 않습니다. 대상 화면을 확인하세요." }

    private(set) var generation: UInt64 = 0
    private var pending: DirectCommand?
    private var staged: (T, TimeInterval)?

    mutating func stop() {
        generation &+= 1
        checkingResult = false
        pending = nil
        staged = nil
    }

    mutating func begin(_ command: DirectCommand) -> UInt64? {
        stop()
        guard command != .stop else { return nil }
        releasedForExecution = false
        focusRequested = false
        scrollRequested = false
        pending = command
        return generation
    }

    mutating func stage(_ target: T, id: UInt64, now: TimeInterval) -> Bool {
        guard id == generation, pending != nil, staged == nil else { return false }
        staged = (target, now)
        return true
    }

    func stagedTarget(id: UInt64, command: DirectCommand) -> T? {
        guard id == generation, pending == command else { return nil }
        return staged?.0
    }

    func expired(id: UInt64, now: TimeInterval) -> Bool {
        guard id == generation, let (_, start) = staged else { return false }
        return now >= start + 30
    }

    func matches(_ target: T, id: UInt64, now: TimeInterval) -> Bool {
        guard id == generation, let (original, start) = staged else { return false }
        return now >= start + 0.6 && now < start + 30 && original == target
    }

    mutating func afterScroll(_ fresh: T, id: UInt64, now: TimeInterval) throws -> UInt64 where T: DirectViewport {
        guard let (original, _) = staged, matches(original, id: id, now: now),
              let command = pending, original.matchesViewport(fresh, afterScroll: scrollRequested), !fresh.needsScroll,
              let next = begin(command) else { throw DirectFault.changed }
        markScrollRequest()
        return next
    }

    mutating func approve(_ target: T, id: UInt64, now: TimeInterval) -> DirectCommand? {
        guard id == generation, staged != nil else { return nil }
        defer { stop() }
        guard matches(target, id: id, now: now) else { return nil }
        releasedForExecution = true
        return pending
    }
}

/// Compare two independent reads as well as the staged and confirmed snapshots.
/// Retain no other controls' text. This fingerprint is process-local.
struct DirectContext: Equatable {
    private let fingerprint: Int
    private let count: Int

    struct Scan {
        private var hash = Hasher()
        private var count = 0

        mutating func add(_ role: String, _ value: String) {
            hash.combine(role)
            hash.combine(value)
            if !value.isEmpty { count += 1 }
        }

        func finish() -> DirectContext {
            DirectContext(fingerprint: hash.finalize(), count: count)
        }
    }

    func verified(against original: DirectContext, document: String?, elapsed: TimeInterval) -> Bool {
        self == original && (count > 0 || document?.isEmpty == false) && (0..<0.5).contains(elapsed)
    }
}

enum DirectStep: Equatable {
    case focus, unchanged, dispatch, refuseFocus, refuseChange, expired

    // A focus request can run script or change the page. The caller must
    // obtain another snapshot and re-enter this decision before any write.
    static func decide<T>(_ session: DirectSession<T>, target: T, id: UInt64,
                          now: TimeInterval, command: DirectCommand, previous: String?,
                          focused: Bool, afterFocus: Bool) -> DirectStep {
        guard session.stagedTarget(id: id, command: command) != nil else { return .refuseChange }
        guard session.matches(target, id: id, now: now) else {
            return session.expired(id: id, now: now) ? .expired : .refuseChange
        }
        switch command {
        case .fill(_, let value):
            guard let previous else { return .refuseChange }
            if previous == value { return .unchanged }
            if !focused { return afterFocus ? .refuseFocus : .focus }
            return .dispatch
        case .press, .pressAndCheck: return previous == nil && !afterFocus ? .dispatch : .refuseChange
        case .stop: return .refuseChange
        }
    }
}

struct DirectReadback {
    /// Waits between reads: 80, 240, 560 and 1060 ms after dispatch.
    static let delays = [80, 160, 320, 500]
    /// The closest pair of reads in that schedule.
    static let minimumGap = 160

    /// How long to wait before read `index` (0...3), given the milliseconds
    /// since dispatch. Enabled: aim at the fixed times so slow reads do not add
    /// up, but keep the minimum gap after the previous read even when late.
    /// The last read never starts before 1060 ms. Off: the plain relative wait.
    static func waitMilliseconds(index: Int, elapsed: Int, enabled: Bool) -> Int {
        guard enabled else { return delays[index] }
        let due = delays[...index].reduce(0, +)
        return max(due - max(elapsed, 0), index == 0 ? 0 : minimumGap)
    }

    /// Progress only, never success. It crosses to the main actor, so it can
    /// arrive after a stop or a result. Check it again right before display.
    struct Progress: Equatable, Sendable {
        let revision: Int
        func isCurrent(revision: Int, checkingResult: Bool) -> Bool {
            checkingResult && self.revision == revision
        }
    }

    private var matches = 0
    private var samples = 0
    private var progressSent = false
    // In recovery mode keep observing until the end of the sampling
    // window. A late rollback invalidates an early pair of exact reads.
    let requireStableTail: Bool
    init(requireStableTail: Bool = false) { self.requireStableTail = requireStableTail }
    var confirmedAtEnd: Bool {
        matches >= 2 && (!requireStableTail || samples >= Self.delays.count)
    }
    mutating func observe(_ exact: Bool) -> Bool {
        samples += 1
        matches = exact ? matches + 1 : 0
        return !requireStableTail && confirmedAtEnd
    }

    /// Call after each observe. Returns a value once, at the first pair of
    /// exact reads that still has reads to come; a rollback does not re-arm it.
    mutating func takeProgress(revision: Int) -> Progress? {
        guard requireStableTail, !progressSent, matches >= 2, samples < Self.delays.count else { return nil }
        progressSent = true
        return Progress(revision: revision)
    }
}

/// Shared by AppKit selectors and the headless panel tests. Interrupting
/// readback must consume the new gesture, not start speech or a new lookup.
enum DirectPanelAction { case submit, lookup, dictate }
@MainActor protocol DirectPanelEvents: AnyObject {
    var interruptionNotice: String? { get }
    func interrupt(_ notice: String)
    func startSearch()
    func startDictation()
}
extension DirectPanelEvents {
    func route(_ action: DirectPanelAction) {
        if let notice = interruptionNotice {
            interrupt(notice)
            return
        }
        switch action {
        case .submit, .lookup: startSearch()
        case .dictate: startDictation()
        }
    }
}
