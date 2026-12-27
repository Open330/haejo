import Foundation

@MainActor func testDirectRecovery() async throws {
    struct Fake: DirectViewport {
        var hash = 12, window = 7, url = "file:///one", text = "Bottom"
        var path = [1, 4, 12], position = 980, needsScroll = true
        var anchor: Self {
            var copy = self
            copy.position = 0
            copy.needsScroll = false
            return copy
        }
    }
    precondition(!DirectOptions([]).enabled && !DirectOptions(["--direct-trace"]).enabled)
    precondition(DirectOptions(["--live-direct-recovery"]).enabled)
    var stopped = DirectSession<Fake>()
    stopped.markScrollRequest()
    stopped.stop()
    precondition(stopped.notice("중단").contains("스크롤"))
    enum Change: CaseIterable {
        case stable, stale, background, disabled, replaced, window, navigation, text, parent, covered, cancelled,
             expired, unsupported, noCard, before, hash, visible, movedOffscreen
    }
    for change in Change.allCases {
        let enabled = change != .disabled
        var original = Fake()
        if change == .visible || change == .movedOffscreen { original.needsScroll = false }
        var current = original
        if change == .before { current.text = "Pay" }
        if change == .movedOffscreen { current.position += 500; current.needsScroll = true }
        var session = DirectSession<Fake>()
        let command = DirectCommand.press("Bottom")
        let id = session.begin(command)!
        if change != .noCard { precondition(session.stage(original, id: id, now: 0)) }
        var time = 1.0, scrolls = 0, presses = 0, cards = 0
        do {
            if !current.needsScroll {
                precondition(session.approve(current, id: id, now: time) == command)
                continue
            }
            try await DirectReveal.run(enabled: enabled, target: current, finished: change == .stale ? 0 : time,
                command: command, id: id, session: { session }, now: { time }, foreground: { change != .background },
                scroll: { _ in
                    scrolls += 1
                    if change == .unsupported { throw DirectFault.outside }
                }, rescan: {
                    var next = current
                    next.position = 200
                    next.needsScroll = change == .covered
                    switch change {
                    case .replaced: next.path[2] += 1
                    case .hash: next.hash += 1
                    case .window: next.window += 1
                    case .navigation: next.url += "/new"
                    case .text: next.text = "Pay"
                    case .parent: next.path[1] += 1
                    case .cancelled: session.stop()
                    case .expired: time = 31
                    default: break
                    }
                    return (next, time)
                }, newCard: { target in
                    let next = try session.afterScroll(target, id: id, now: time)
                    precondition(next != id && session.scrollRequested)
                    precondition(session.stage(target, id: next, now: time))
                    cards += 1
                    precondition(session.approve(target, id: id, now: 2) == nil)
                    precondition(!session.releasedForExecution)
                    let step = DirectStep.decide(session, target: target, id: next, now: 2, command: command, previous: nil, focused: false, afterFocus: false)
                    precondition(step == .dispatch)
                    for _ in 0...1 where session.approve(target, id: next, now: 2) != nil { presses += 1 }
                })
        } catch is DirectFault {}
        precondition(cards == ([Change.stable, .movedOffscreen].contains(change) ? 1 : 0), "\(change)")
        precondition(presses == cards)
        precondition(scrolls == ([Change.disabled, .stale, .background, .noCard, .before, .visible].contains(change) ? 0 : 1))
    }
    // A single approved scroll never grants a write, even for an unknown
    // verb or field. Only a second approval can move focus and dispatch.
    for command in [DirectCommand.press("Confirm"), .fill("Details", "value")] {
        var session = DirectSession<Fake>()
        let hidden = Fake(), shown = Fake(position: 120, needsScroll: false)
        let id = session.begin(command)!
        precondition(session.stage(hidden, id: id, now: 0))
        var next: UInt64 = 0, focus = 0, effects = 0
        let isField = command == .fill("Details", "value")
        func approve(_ generation: UInt64, _ time: Double) async throws {
            _ = try await DirectApproval.run(id: generation, command: command, baseline: 0,
                session: { session }, now: { time }, scan: { _ in
                    if generation == id {
                        try await DirectReveal.run(enabled: true, target: hidden, finished: time,
                            command: command, id: id, session: { session }, now: { time },
                            foreground: { true }, scroll: { _ in }, rescan: { (shown, time) },
                            newCard: { target in
                                next = try session.afterScroll(target, id: id, now: time)
                                precondition(session.stage(target, id: next, now: time))
                            })
                        throw DirectFault.cancelled
                    }
                    return (shown, time)
                }, previous: { _ in isField ? "old" : nil }, identity: { $0.hash },
                currentFocus: { focus }, foreground: { true }, difference: { _,_ in .changed },
                requestFocus: { focus = $0.hash }, dispatch: { target in
                    precondition(session.approve(target, id: generation, now: time) == command)
                    effects += 1
                })
        }
        do { try await approve(id, 1); preconditionFailure() } catch DirectFault.cancelled {}
        precondition(next != id && focus == 0 && effects == 0)
        do { try await approve(id, 2); preconditionFailure() } catch DirectFault.cancelled {}
        do {
            try await DirectReveal.run(enabled: true, target: hidden, finished: 2, command: command,
                id: next, session: { session }, now: { 2 }, foreground: { true },
                scroll: { _ in preconditionFailure() }, rescan: { preconditionFailure() },
                newCard: { _ in preconditionFailure() })
            preconditionFailure()
        } catch DirectFault.occluded {}
        precondition(effects == 0 && focus == 0)
        try await approve(next, 2)
        precondition(effects == 1 && focus == (isField ? shown.hash : 0))
    }
    precondition(DirectClick.message(enabled: true, expanded: false).contains("눌렀으나 결과 미확인"))
    precondition(DirectClick.message(enabled: false, expanded: false) == "클릭 요청을 보냈습니다. 다시 누르기 전에 대상 화면에서 결과를 확인하세요.")
    precondition(DirectClick.expanded(before: false, samples: [true, true]))
    for states: [Bool?] in [[true], [true,false], [true,nil], [nil,nil]] {
        precondition(!DirectClick.expanded(before: false, samples: states))
    }
    precondition(!DirectClick.expanded(before: true, samples: [true,true]))
}
