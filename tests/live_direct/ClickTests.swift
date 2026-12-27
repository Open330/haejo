import Foundation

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
