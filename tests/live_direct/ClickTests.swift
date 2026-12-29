import Foundation
import CoreGraphics

// Stand-in for the isolated page. Visible feedback and AX success can both
// be true while the business values remain unchanged.
private struct SyntheticScreen: Equatable {
    var window = 1, document = 1, page = 1
    var choice = "none", note = "initial"
}

private struct FakeAXButton: Equatable {
    var node: Int
    var name: String
    var screen: SyntheticScreen
    enum Effect { case normal, noChange, wrong, duplicate, navigate, unrelated }

    func press(_ effect: Effect, into state: inout SyntheticScreen) -> Bool {
        switch effect {
        case .normal:
            if name == "Next" { state.page += 1 }
            else { state.choice = name.lowercased() }
        case .noChange: break
        case .wrong: state.choice = "bottom"
        case .duplicate: state.page += 2
        case .navigate: state.page += 1; state.document += 1
        case .unrelated: state.page += 1; state.note = "edited"
        }
        return true
    }
}

func testDirectClickOutcomes() {
    testRequestedText()

    func trial(_ name: String, _ effect: FakeAXButton.Effect, expected: SyntheticScreen,
               reverted: Bool = false, interrupted: Bool = false, replacement: Bool = false) -> Bool {
        var session = DirectSession<FakeAXButton>()
        var screen = SyntheticScreen()
        let button = FakeAXButton(node: 1, name: name, screen: screen)
        let command = DirectCommand.press(name)
        let id = session.begin(command)!
        precondition(session.stage(button, id: id, now: 10))
        var observed = button
        if replacement { observed.node += 1 }
        if interrupted { session.stop() }
        let step = DirectStep.decide(session, target: observed, id: id, now: 11, command: command,
                                     previous: nil, focused: false, afterFocus: false)
        guard step == .dispatch, session.approve(observed, id: id, now: 11) == command else {
            precondition((replacement || interrupted) && !session.releasedForExecution)
            return false
        }
        precondition(observed.press(effect, into: &screen))
        precondition(session.approve(observed, id: id, now: 12) == nil)
        var stable = DirectReadback()
        precondition(!stable.observe(screen == expected && expected != button.screen))
        if reverted { screen = button.screen }
        return stable.observe(screen == expected && expected != button.screen)
    }

    let next = SyntheticScreen(page: 2)
    precondition(trial("Next", .normal, expected: next))
    precondition(trial("Top", .normal, expected: SyntheticScreen(choice: "top")))
    precondition(trial("Bottom", .normal, expected: SyntheticScreen(choice: "bottom")))
    for effect in [FakeAXButton.Effect.noChange, .wrong, .duplicate, .navigate, .unrelated] {
        precondition(!trial("Next", effect, expected: next))
    }
    precondition(!trial("Next", .normal, expected: next, reverted: true))
    precondition(!trial("Next", .normal, expected: next, interrupted: true))
    precondition(!trial("Next", .normal, expected: next, replacement: true))
}

private func testRequestedText() {
    typealias Proof = DirectTextEvidence<Int>
    let result = Proof(node: 2, frame: CGRect(x: 1, y: 1, width: 30, height: 18))
    let replacement = Proof(node: 3, frame: result.frame)
    let page = SyntheticScreen(page: 2)
    func checked(_ first: Proof?, _ second: Proof?, before: Proof? = nil,
                 screen: SyntheticScreen? = nil, last: SyntheticScreen? = nil) -> Bool {
        Proof.confirmed(before: before, elapsed: .milliseconds(1060), samples: [(screen ?? page, first), (last ?? page, second)]) {
            $0.window == 1 && $0.document == 1
        }
    }
    precondition(checked(result, result))
    for ms in [120, 299, 300, 1059] {
        precondition(!Proof.confirmed(before: nil, elapsed: .milliseconds(ms),
                                      samples: [(page, result), (page, result)]) { _ in true })
    }
    precondition(DirectCommand.permitsCheckedClick(["Next", "", "Next page"]))
    for extra in ["구독 취소", "결제", "Delete", "PIN"] {
        precondition(!DirectCommand.permitsCheckedClick(["Next", "", "", extra]))
    }
    for text in ["저장 안됨", "저장 안 돼", "Cannot load", "can't save", "can’t save"] {
        precondition(DirectCommand.request("“Next” 눌러서 “\(text)” 확인해", enabled: true) == nil)
    }
    precondition(!checked(result, result, before: result))
    precondition(!checked(result, nil))
    precondition(!checked(nil, nil))
    precondition(!checked(result, replacement))
    precondition(!checked(result, result, last: SyntheticScreen()))
    for changed in [SyntheticScreen(window: 2), SyntheticScreen(document: 2)] {
        precondition(!checked(result, result, screen: changed, last: changed))
    }
    precondition(!Proof.confirmed(before: nil, elapsed: .milliseconds(1060), samples: [(page, result)]) { _ in true })

    let request = DirectCommand.pressAndCheck("Next", "2페이지")
    for stop in [true, false] {
        var state = DirectSession<Int>()
        let id = state.begin(request)!
        precondition(state.stage(12, id: id, now: 1))
        if stop { state.stop() }
        let step = DirectStep.decide(state, target: 12, id: id, now: 2, command: request,
                                     previous: nil, focused: false, afterFocus: false)
        precondition(step == (stop ? .refuseChange : .dispatch))
        precondition(state.approve(12, id: id, now: 2) == (stop ? nil : request))
        precondition(state.approve(12, id: id, now: 3) == nil)
    }
}
