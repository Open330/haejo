import Foundation

/// One already-confirmed operation. Reads may suspend. No suspension is
/// permitted between the last validation and consuming the approval.
@MainActor enum DirectApproval {
    static func run<T: Equatable, Focus: Equatable>(
        id: UInt64, command: DirectCommand, baseline: Focus?,
        session: () -> DirectSession<T>, now: () -> TimeInterval,
        scan: (Bool) async throws -> (T, TimeInterval),
        previous: (T) -> String?, identity: (T) -> Focus,
        currentFocus: () throws -> Focus, foreground: () -> Bool,
        difference: (T, T) -> DirectFault,
        requestFocus: (T) throws -> Void, dispatch: (T) throws -> Void
    ) async throws -> DirectStep {
        var afterFocus = false
        var retried = false
        while true {
            guard session().stagedTarget(id: id, command: command) != nil,
                  !Task.isCancelled else { throw DirectFault.cancelled }
            let (target, finished) = try await scan(afterFocus)
            guard !Task.isCancelled, let original = session().stagedTarget(id: id, command: command)
            else { throw DirectFault.cancelled }
            guard foreground() else { throw DirectFault.foreground }
            guard original == target else { throw difference(target, original) }
            var focused = false
            if case .fill = command {
                guard let baseline else { throw DirectFault.focus }
                let active = try currentFocus()
                guard active == (afterFocus ? identity(target) : baseline) else { throw DirectFault.focusMoved }
                focused = active == identity(target)
            }
            guard !Task.isCancelled, foreground() else { throw DirectFault.foreground }
            let time = now()
            guard time >= finished, time - finished < 0.03 else {
                guard !retried else { throw DirectFault.stale }
                retried = true
                continue
            }
            let step = DirectStep.decide(session(), target: target, id: id, now: time,
                                         command: command, previous: previous(target),
                                         focused: focused, afterFocus: afterFocus)
            switch step {
            case .refuseChange: throw DirectFault.changed
            case .expired: throw DirectFault.expired
            case .refuseFocus: throw DirectFault.focus
            case .unchanged: return step
            case .focus:
                try requestFocus(target)
                afterFocus = true
                retried = false
            case .dispatch:
                try dispatch(target)
                return step
            }
        }
    }
}
