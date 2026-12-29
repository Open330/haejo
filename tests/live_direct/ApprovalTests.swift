import Foundation

@MainActor func testApprovalOrder() async {
    @MainActor final class Panel: DirectPanelEvents {
        var session: DirectSession<Target>
        var starts = 0
        var notices: [String] = []
        init(_ snapshot: DirectSession<Target>) { session = snapshot }
        var interruptionNotice: String? { session.interruptionNotice }
        func interrupt(_ notice: String) { notices.append(notice); session.stop() }
        func startSearch() { starts += 1 }
        func startDictation() { starts += 1 }
    }
    struct Target: Equatable {
        var node = 8, document = 1, context = 2
    }
    enum Scenario: CaseIterable {
        case normal, staleAfterFocus, movedAfterStaleFocus, moved, movedDuringRetry, staleTwice, replaced, context, navigation
        case cancelledBeforeRead, cancelledAfterFocus, uncertain, lostFocus, noBaseline, expired
    }
    for scenario in Scenario.allCases {
        var session = DirectSession<Target>()
        let target = Target()
        let command = DirectCommand.fill("Note", "sample")
        let id = session.begin(command)!
        precondition(session.stage(target, id: id, now: 1))
        var scans = 0, requests = 0, writes = 0, active = 3
        func run() async throws -> DirectStep {
            try await DirectApproval.run(
                id: id, command: command, baseline: scenario == .noBaseline ? nil : 3,
                session: { session }, now: { scenario == .expired ? 31 : 2 },
                scan: { refocused in
                    scans += 1
                    await Task.yield()
                    var result = target
                    if scenario == .cancelledBeforeRead { session.stop() }
                    if scenario == .moved || (scenario == .movedDuringRetry && scans > 1) { active = 5 }
                    if refocused {
                        switch scenario {
                        case .replaced: result.node += 1
                        case .navigation: result.document += 1
                        case .context: result.context += 1
                        case .cancelledAfterFocus: session.stop()
                        case .lostFocus: active = 5
                        case .movedAfterStaleFocus where scans == 3: active = 5
                        default: break
                        }
                    }
                    let stale = scenario == .staleTwice ||
                        (scans == 2 && (scenario == .staleAfterFocus || scenario == .movedAfterStaleFocus)) || (scenario == .movedDuringRetry && scans == 1)
                    return (result, scenario == .expired ? 31 : stale ? 1.9 : 2)
                },
                previous: { _ in "initial" }, identity: { $0.node },
                currentFocus: { active }, foreground: { true }, difference: { _, _ in .changed },
                requestFocus: {
                    session.markFocusRequest()
                    requests += 1
                    if scenario == .uncertain { throw DirectFault.focusUncertain }
                    active = $0.node
                },
                dispatch: {
                    guard session.approve($0, id: id, now: 2) == command else { throw DirectFault.expired }
                    writes += 1
                })
        }
        var reason: DirectFault?
        do { _ = try await run() } catch { reason = error as? DirectFault }
        if scenario == .normal || scenario == .staleAfterFocus {
            let expectedScans = scenario == .normal ? 2 : 3
            precondition(reason == nil && requests == 1 && writes == 1 && scans == expectedScans)
            session.beginVerification()
            for action in [DirectPanelAction.submit, .lookup, .dictate] {
                let panel = Panel(session)
                panel.route(action)
                precondition(panel.starts == 0 && panel.notices == [DirectSession<Target>.sentNotice])
                precondition(!panel.session.checkingResult && panel.session.releasedForExecution)
                panel.route(action)
                precondition(panel.starts == 1)
            }
            _ = try? await run()
            precondition(scans == expectedScans && writes == 1)
        } else {
            precondition(reason != nil && writes == 0, "\(scenario)")
            switch scenario {
            case .cancelledAfterFocus, .movedAfterStaleFocus, .lostFocus, .uncertain, .navigation, .replaced, .context:
                precondition(requests == 1)
                session.stop()
                precondition(session.notice("중단").contains("초점"))
                if scenario == .uncertain {
                    active = target.node // a delayed reply must never start another write
                    precondition(reason!.instruction.contains("불확실"))
                    _ = try? await run()
                    precondition(writes == 0)
                }
                _ = session.begin(command)
                precondition(!session.focusRequested)
            default: precondition(requests == 0)
            }
            if scenario == .staleTwice || scenario == .movedDuringRetry { precondition(scans == 2) }
        }
    }
}
