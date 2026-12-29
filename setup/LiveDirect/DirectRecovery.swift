import Foundation
import CoreGraphics

struct DirectOptions: Sendable {
    let enabled: Bool
    init(_ arguments: [String]) { enabled = arguments.contains("--live-direct-recovery") }
    static let current = DirectOptions(ProcessInfo.processInfo.arguments)
}

protocol DirectViewport: Equatable {
    var needsScroll: Bool { get }
    var height: Double { get }
    var width: Double { get }
    // Geometry is checked separately only for the scroll transition.
    var anchor: Self { get }
}

extension DirectViewport {
    func matchesViewport(_ fresh: Self, afterScroll: Bool) -> Bool {
        let tolerance = afterScroll ? 1.0 : 0.0
        return anchor == fresh.anchor && abs(height - fresh.height) <= tolerance
            && abs(width - fresh.width) <= tolerance
    }
}

@MainActor enum DirectReveal {
    static func run<T: DirectViewport>(
        enabled: Bool, target: T, finished: TimeInterval, command: DirectCommand, id: UInt64,
        session: () -> DirectSession<T>, now: () -> TimeInterval, foreground: () -> Bool,
        scroll: (T) throws -> Void, rescan: () async throws -> (T, TimeInterval),
        newCard: (T) throws -> Void
    ) async throws {
        guard target.needsScroll else { throw DirectFault.changed }
        guard enabled, !session().scrollRequested else { throw DirectFault.occluded }
        func validate(_ candidate: T, _ stamp: TimeInterval) throws {
            guard !Task.isCancelled, let original = session().stagedTarget(id: id, command: command)
            else { throw DirectFault.cancelled }
            guard foreground() else { throw DirectFault.foreground }
            guard original.matchesViewport(candidate, afterScroll: session().scrollRequested) else { throw DirectFault.changed }
            let time = now()
            guard session().matches(original, id: id, now: time) else { throw DirectFault.expired }
            guard (0..<0.03).contains(time - stamp) else { throw DirectFault.stale }
        }
        try validate(target, finished)
        try scroll(target)
        let (fresh, stamp) = try await rescan()
        try validate(fresh, stamp)
        guard !fresh.needsScroll else { throw DirectFault.occluded }
        try newCard(fresh)
    }
}

enum DirectClick: String {
    case expanded, collapsed, unverified

    static func outcome(before: Bool?, samples: [Bool?]) -> Self {
        guard let before, samples == [!before, !before] else { return .unverified }
        return before ? .collapsed : .expanded
    }

    func message(enabled: Bool) -> String {
        if !enabled { return "클릭 요청을 보냈습니다. 다시 누르기 전에 대상 화면에서 결과를 확인하세요." }
        switch self {
        case .expanded: return "같은 버튼이 펼쳐진 것을 확인했습니다."
        case .collapsed: return "같은 버튼이 접힌 것을 확인했습니다."
        case .unverified: return "눌렀으나 결과 미확인 · 다시 누르기 전에 대상 화면을 확인하세요."
        }
    }
}

// Compare only after dispatch. Pre-dispatch approval always uses full snapshot equality.
struct DirectTextEvidence<ID: Equatable>: Equatable {
    let node: ID
    let frame: CGRect

    // A fast pair of scans can both precede a transient 300 ms rollback.
    static var observationWindow: Duration { .milliseconds(1060) }

    static func confirmed<Snapshot: Equatable>(
        before: Self?, elapsed: Duration, samples: [(snapshot: Snapshot, evidence: Self?)],
        sameTarget: (Snapshot) -> Bool
    ) -> Bool {
        guard before == nil, elapsed >= observationWindow, samples.count == 2,
              let first = samples[0].evidence, first == samples[1].evidence,
              samples[0].snapshot == samples[1].snapshot else { return false }
        return sameTarget(samples[0].snapshot)
    }
}
