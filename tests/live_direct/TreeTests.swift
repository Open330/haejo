import Foundation

func testTreeDiagnostics() throws {
    typealias Node = DirectTreeNode<Int>
    let tree = [
        Node(id: 10, token: 10, role: "AXWindow", parent: nil, web: false, children: [11,12]),
        Node(id: 11, token: 11, role: "AXToolbar", parent: 0, web: false, children: [43,44]),
        Node(id: 12, token: 12, role: "AXWebArea", parent: 0, web: true, children: [13]),
        Node(id: 13, token: 13, role: "AXButton", parent: 2, web: true, children: [])]
    let path = try DirectPath(tree: tree, target: 3)
    var events = [String]()
    for (index, depth, final, reject) in [(1, nil, false, false), (2, 1, false, true), (3, 0, true, true), (1, nil, true, true)] as [(Int,Int?,Bool,Bool)] {
        do {
            try path.check(tree[index], index: index, depth: depth, final: final,
                           read: { throw DirectFault.attribute("AXChildren", -25202) }, log: { events.append($0) })
            precondition(!reject)
        } catch DirectFault.attribute { precondition(reject) }
    }
    precondition(events.count == 1 && events[0].contains("drift=unreadable"))
    do {
        try path.check(tree[2], index: 2, depth: 1, final: true,
                       read: { ("AXWebArea", [13,14]) }, log: { events.append($0) })
        preconditionFailure()
    } catch DirectFault.treeChanged {}
    precondition(directHit(75, target: 13) { _ in 13 })
    for change in ["url", "text", "parent", "same"] {
        var reached = false
        do {
            try directFinalCheck(expected: ["url1", "Next"], read: {
                [change == "url" ? "url2" : "url1", change == "text" ? "Other" : "Next"]
            }, path: {
                try path.validate(depth: 1, role: "AXWebArea", children: change == "parent" ? [14] : [13])
            }, current: { reached = true })
        } catch DirectFault.contextChanged { precondition(change == "url" || change == "text") }
          catch DirectFault.treeChanged { precondition(change == "parent") }
        precondition(reached == (change == "same"))
    }
    // VM Q8 r1 Bottom-1, generation 49. Child identity was not logged.
    // Replay only the observed transition with a synthetic child.
    let group = Node(id: 19, token: 1685023809, role: "AXGroup", parent: 5,
                     web: false, children: [])
    try path.check(group, index: 19, depth: nil, final: false,
                   read: { ("AXGroup", [900]) }, log: { events.append($0) })
    precondition(events.last == "drift=count index=19 parent=5 node=1685023809 role=AXGroup scope=chrome depth=-1 old_count=0 new_count=1")
    let bar = tree[1]
    precondition(bar.change(role: bar.role, children: [44,43]) == "order")
    precondition(bar.change(role: bar.role, children: [43]) == "count")
    precondition(bar.change(role: bar.role, children: [43,45]) == "replacement")
    precondition(bar.change(role: "AXGroup", children: bar.children) == "role")
    precondition(bar.diagnostic(index: 1, depth: nil, change: "count", count: 1).contains("role=AXToolbar scope=chrome"))
    try path.validate(depth: 2, role: "AXWindow", children: [99,12])
    for ids in [[14],[13,13],[]] {
        do { try path.validate(depth: 1, role: "AXWebArea", children: ids); preconditionFailure() }
        catch DirectFault.treeChanged {}
    }
    do { try path.validate(depth: 0, role: "AXButton", children: [88]); preconditionFailure() }
    catch DirectFault.treeChanged {}
}

@MainActor func testTreeApproval() async throws {
    typealias Node = DirectTreeNode<Int>
    struct Screen: Equatable {
        let path: DirectPath<Int>
        var window = 139
        var document = "file:///one"
        var text = "Next"
    }
    enum Change: CaseIterable {
        case stable, unrelated, sameNameReplacement, hash, parent, navigation, window, text
        case covered, duplicate, cancelled, noApproval
    }
    func screen(_ change: Change) throws -> Screen {
        let target = change == .sameNameReplacement ? 52 : 51
        let container = change == .parent ? 22 : 21
        let tree = [
            Node(id: 10, token: 10, role: "AXWindow", parent: nil, web: false,
                 children: [container, change == .unrelated ? 98 : 99]),
            Node(id: container, token: 21, role: "AXWebArea", parent: 0, web: true, children: [target]),
            Node(id: target, token: change == .hash ? 59 : 51, role: "AXButton", parent: 1,
                 web: true, children: [])]
        var value = Screen(path: try DirectPath(tree: tree, target: 2))
        if change == .navigation { value.document = "file:///two" }
        if change == .window { value.window += 1 }
        if change == .text { value.text = "Confirm" }
        guard directHit(change == .covered ? 90 : target, target: target, parent: { _ in nil }) else { throw DirectFault.occluded }
        if change == .duplicate { throw DirectFault.duplicate }
        return value
    }
    for change in Change.allCases {
        var session = DirectSession<Screen>()
        let action = DirectCommand.press("Next")
        let id = session.begin(action)!
        let original = try screen(.stable)
        if change != .noApproval { precondition(session.stage(original, id: id, now: 1)) }
        var effects: [Int] = []
        func run() async throws -> DirectStep {
            try await DirectApproval.run(id: id, command: action, baseline: 0, session: { session }, now: { 2 },
                scan: { _ in
                    if change == .cancelled { session.stop() }
                    return (try screen(change), 2)
                }, previous: { _ in nil }, identity: { $0.path.entries[0].id }, currentFocus: { 0 },
                foreground: { true }, difference: { _,_ in .changed },
                requestFocus: { _ in preconditionFailure() },
                dispatch: { current in
                    guard session.approve(current, id: id, now: 2) == action else { throw DirectFault.expired }
                    effects.append(current.path.entries[0].id)
                })
        }
        for attempt in 1...2 {
            do {
                _ = try await run()
                precondition(attempt == 1 && (change == .stable || change == .unrelated))
            } catch DirectFault.cancelled {
                precondition(change == .cancelled || change == .noApproval || attempt == 2)
            } catch DirectFault.occluded { precondition(change == .covered) }
              catch DirectFault.duplicate { precondition(change == .duplicate) }
              catch DirectFault.changed {
                precondition([Change.sameNameReplacement, .hash, .parent, .navigation, .window, .text].contains(change))
            }
        }
        precondition(effects == (change == .stable || change == .unrelated ? [51] : []), "\(change)")
    }
}
