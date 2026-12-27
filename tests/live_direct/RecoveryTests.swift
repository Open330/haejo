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
    for label in ["Send", "Pay", "삭제"] {
        precondition(DirectReveal.requiresNewCard(.press(label), labels: []))
        precondition(DirectReveal.requiresNewCard(.press("Other"), labels: [label]))
    }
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
        var time = 1.0, scrolls = 0, presses = 0
        do {
            let (target, _) = try await DirectReveal.run(enabled: enabled, target: current, finished: change == .stale ? 0 : time,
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
                }, relocate: { try session.relocate($0, id: id, now: time) })
            for _ in 0...1 where session.approve(target, id: id, now: time) != nil { presses += 1 }
        } catch is DirectFault {}
        precondition(presses == ([Change.stable, .visible, .movedOffscreen].contains(change) ? 1 : 0), "\(change)")
        precondition(scrolls == ([Change.disabled, .stale, .background, .noCard, .before, .visible].contains(change) ? 0 : 1))
    }
    precondition(DirectClick.message(enabled: true, expanded: false).contains("눌렀으나 결과 미확인"))
    precondition(DirectClick.message(enabled: false, expanded: false) == "클릭 요청을 보냈습니다. 다시 누르기 전에 대상 화면에서 결과를 확인하세요.")
    precondition(DirectClick.expanded(before: false, samples: [true, true]))
    for states: [Bool?] in [[true], [true,false], [true,nil], [nil,nil]] {
        precondition(!DirectClick.expanded(before: false, samples: states))
    }
    precondition(!DirectClick.expanded(before: true, samples: [true,true]))
}
