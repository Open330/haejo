import Foundation

// Node identity includes the actual AX object, not just its hash. A snapshot
// retains the root-to-target chain, not the identity of unrelated controls.
struct DirectTreeNode<ID: Equatable>: Equatable {
    let id: ID
    let token: UInt
    let role: String
    let parent: Int?
    let web: Bool
    let children: [ID]

    func change(role other: String?, children current: [ID]) -> String? {
        if role != other { return "role" }
        if children == current { return nil }
        if children.count != current.count { return "count" }
        // Distinguish a reorder from replacement including repeated IDs.
        var rest = current
        for child in children {
            guard let i = rest.firstIndex(of: child) else { return "replacement" }
            rest.remove(at: i)
        }
        return "order"
    }

    func diagnostic(index: Int, depth: Int?, change: String, count: Int) -> String {
        // Only allow fixed role names, never provider-supplied strings.
        let roles = ["AXWindow","AXWebArea","AXGroup","AXScrollArea","AXToolbar","AXTabGroup",
                     "AXButton","AXLink","AXStaticText","AXTextArea","AXTextField","AXSplitGroup",
                     "AXScrollBar","AXImage","AXList","AXRadioButton","AXCheckBox"]
        let safe = roles.contains(role) ? role : "other"
        let scope = depth == 0 ? "target" : depth != nil ? "ancestor" : web ? "page" : "chrome"
        return "drift=\(change) index=\(index) parent=\(parent ?? -1) node=\(token) role=\(safe) scope=\(scope) depth=\(depth ?? -1) old_count=\(children.count) new_count=\(count)"
    }
}

struct DirectPath<ID: Equatable>: Equatable {
    struct Entry: Equatable {
        let id: ID
        let token: UInt
        let role: String
    }
    let entries: [Entry] // target first
    let children: [ID]

    init(tree: [DirectTreeNode<ID>], target: Int) throws {
        guard tree.indices.contains(target) else { throw DirectFault.treeChanged }
        var result = [Entry]()
        var i = target
        while true {
            let node = tree[i]
            result.append(Entry(id: node.id, token: node.token, role: node.role))
            guard let parent = node.parent else { break }
            guard parent >= 0, parent < i,
                  tree[parent].children.filter({ $0 == node.id }).count == 1
            else { throw DirectFault.treeChanged }
            i = parent
        }
        guard i == 0 else { throw DirectFault.treeChanged }
        entries = result
        children = tree[target].children
    }

    func validate(depth: Int, role: String?, children current: [ID]) throws {
        guard entries.indices.contains(depth), role == entries[depth].role else { throw DirectFault.treeChanged }
        if depth == 0 {
            guard children == current else { throw DirectFault.treeChanged }
        } else {
            guard current.filter({ $0 == entries[depth - 1].id }).count == 1 else { throw DirectFault.treeChanged }
        }
    }
}

extension DirectPath {
    // Only the old, off-path references are optional. A fresh page read
    // must succeed, including every sibling that could introduce a duplicate.
    func check(_ node: DirectTreeNode<ID>, index: Int, depth: Int?, final: Bool,
               read: () throws -> (String?, [ID]), log: (String) -> Void) throws {
        let state: (String?, [ID])
        do { state = try read() }
        catch DirectFault.cancelled { throw DirectFault.cancelled }
        catch where depth == nil && !final {
            log(node.diagnostic(index: index, depth: nil, change: "unreadable", count: -1))
            return
        }
        let (role, children) = state
        if let change = node.change(role: role, children: children) {
            log(node.diagnostic(index: index, depth: depth, change: change, count: children.count))
            if final && node.web { throw DirectFault.treeChanged }
        }
        if let depth { try validate(depth: depth, role: role, children: children) }
    }
}

func directHit<ID: Equatable>(_ hit: ID, target: ID, parent: (ID) throws -> ID?) rethrows -> Bool {
    var cursor = hit
    for depth in 0...4 {
        if cursor == target { return true }
        guard depth < 4, let next = try parent(cursor) else { return false }
        cursor = next
    }
    return false
}

func directFinalCheck<Context: Equatable>(expected: Context, read: () throws -> Context,
                                          path: () throws -> Void, current: () throws -> Void) throws {
    guard try read() == expected else { throw DirectFault.contextChanged }
    try path()
    try current()
}
