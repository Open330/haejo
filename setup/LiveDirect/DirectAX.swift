import AppKit
import ApplicationServices

// The worker only reads. The main actor consumes one fresh result to perform
// exactly one AX call, never keystrokes, a coordinate click or a retry.
struct DirectAX: @unchecked Sendable, DirectViewport {
    let pid: pid_t
    let windowID: CGWindowID
    let windowFrame: CGRect
    private(set) var frame: CGRect
    let window: AXUIElement
    let element: AXUIElement
    let document: String?
    let title: String
    let subrole: String
    let role: String
    let labels: [String]
    let previous: String?
    // Per-process comparison only. No surrounding page text retained or logged.
    private(set) var context: DirectContext?

    private(set) var path: DirectPath<AXUIElement>?
    private(set) var visible: DirectContext?
    private(set) var webURL: String?
    private(set) var targetURL: String?

    private(set) var needsScroll = false
    private(set) var expanded: Bool?
    private(set) var evidence: DirectTextEvidence<AXUIElement>?
    // Only page text/context and the requested new evidence may differ.
    // Never use this narrower comparison for an approval or a retry.
    func sameClickTarget(_ fresh: DirectAX) -> Bool {
        var expected = self
        expected.visible = fresh.visible
        expected.context = fresh.context
        expected.evidence = fresh.evidence
        return !needsScroll && expected == fresh
    }

    var width: Double { frame.width }
    var height: Double { frame.height }
    var anchor: DirectAX {
        var copy = self
        copy.frame = .zero
        copy.needsScroll = false
        return copy
    }

    func expansionSample(_ fresh: DirectAX) -> Bool? {
        var expected = self
        guard role == "AXButton", let expanded else { return nil }
        expected.expanded = !expanded
        guard expected == fresh else { return nil }
        return fresh.expanded
    }

    @MainActor func reveal() throws {
        guard DirectOptions.current.enabled, needsScroll, !Task.isCancelled,
              NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
              AXUIElementPerformAction(element, "AXScrollToVisible" as CFString) == .success
        else { throw DirectFault.occluded }
    }

    var token: CFHashCode { CFHash(element) }

    private static func read(_ node: AXUIElement, _ key: String) throws -> CFTypeRef? {
        guard !Task.isCancelled else { throw DirectFault.cancelled }
        AXUIElementSetMessagingTimeout(node, 0.25)
        var out: CFTypeRef?
        let result = AXUIElementCopyAttributeValue(node, key as CFString, &out)
        switch result {
        case .success: return out
        case .attributeUnsupported, .noValue: return nil
        default: throw DirectFault.attribute(key, result.rawValue)
        }
    }

    private static func bounds(_ node: AXUIElement) throws -> CGRect {
        var point = CGPoint.zero, size = CGSize.zero
        guard let p = try read(node, "AXPosition"), let s = try read(node, "AXSize"),
              CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID(),
              AXValueGetValue(p as! AXValue, .cgPoint, &point),
              AXValueGetValue(s as! AXValue, .cgSize, &size),
              size.width > 0, size.height > 0 else { throw DirectFault.unsupported }
        return CGRect(origin: point, size: size)
    }

    private static func hit(_ node: AXUIElement, at frame: CGRect) throws -> Bool {
        let system = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(system, 0.25)
        for fraction in [0.2, 0.5, 0.8] {
            var hit: AXUIElement?
            let result = AXUIElementCopyElementAtPosition(system, Float(frame.minX + fraction * frame.width),
                                                         Float(frame.midY), &hit)
            guard result == .success, let hit else {
                if DirectOptions.current.enabled { throw DirectFault.attribute("AXHit", result.rawValue) }
                return false
            }
            guard try directHit(hit, target: node, parent: { cursor in
                guard let parent = try read(cursor, "AXParent"),
                      CFGetTypeID(parent) == AXUIElementGetTypeID() else { return nil }
                return (parent as! AXUIElement)
            }) else { return false }
        }
        return true
    }

    private static func names(_ node: AXUIElement) throws -> [String] {
        var result = try ["AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp", "AXIdentifier"].map {
            try read(node, $0) as? String ?? ""
        }
        if let related = try read(node, "AXTitleUIElement") {
            guard CFGetTypeID(related) == AXUIElementGetTypeID() else { throw DirectFault.unsupported }
            let label = related as! AXUIElement
            guard try read(label, "AXRole") as? String == "AXStaticText" else { throw DirectFault.unsupported }
            result.append(try read(label, "AXValue") as? String ?? "")
            result.append(try read(label, "AXTitle") as? String ?? "")
        }
        return result
    }

    private static func context(_ nodes: [(AXUIElement, String)]) throws -> DirectContext {
        var scan = DirectContext.Scan()
        for (node, role) in nodes {
            if ["AXButton", "AXLink", "AXMenuButton", "AXImage"].contains(role) {
                let labels = try names(node)
                guard labels.contains(where: { !$0.isEmpty }) else { throw DirectFault.unnamed }
                for label in labels { scan.add(role, label) }
                for key in ["AXEnabled", "AXSelected", "AXValue", "AXURL"] {
                    let attribute = try read(node, key)
                    scan.add(key, attribute.map { String(describing: $0) } ?? "")
                }
                continue
            }
            if role == "AXTextField" || role == "AXTextArea" || role == "AXComboBox" {
                let kind = try read(node, "AXSubrole") as? String ?? ""
                guard ["", "AXSearchField", "AXStandardTextField"].contains(kind),
                      try !names(node).contains(where: DirectCommand.isSensitive) else { throw DirectFault.secure }
            }
            let value = try read(node, "AXValue")
            if let number = value as? NSNumber { scan.add(role, number.stringValue) }
            else if let text = value as? String, text.utf8.count <= 4096 { scan.add(role, text) }
            else if role == "AXStaticText", let text = try read(node, "AXTitle") as? String { scan.add(role, text) }
            else { throw DirectFault.unsupported }
        }
        return scan.finish()
    }

    private typealias Node = DirectTreeNode<AXUIElement>
    private struct Snapshot {
        let match: DirectAX
        let tree: [Node]
        let fields: [(AXUIElement, String)]
        let page: DirectContext
        let target: Int
    }

    private static func snapshot(_ command: DirectCommand, pid: pid_t, trace: DirectTrace,
                                 deadline: TimeInterval) throws -> Snapshot {
        let name: String, writing: Bool
        var expectedText: String?
        var evidence: DirectTextEvidence<AXUIElement>?
        switch command {
        case .pressAndCheck(let label, let expected):
            guard DirectOptions.current.enabled else { throw DirectFault.unsupported }
            name = label
            writing = false
            expectedText = expected
        case .press(let label): name = label; writing = false
        case .fill(let label, _): name = label; writing = true
        case .stop: throw DirectFault.cancelled
        }
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.3)
        guard let raw = try read(app, "AXFocusedWindow"), CFGetTypeID(raw) == AXUIElementGetTypeID(),
              let rows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]]
        else { throw DirectFault.window }
        let window = raw as! AXUIElement
        let rect = try bounds(window)
        let windows = LiveOverlayWindowRecord.records(from: rows).filter {
            $0.pid == pid && $0.layer == 0 && $0.complete && $0.bounds == rect
        }
        guard windows.count == 1 else { throw DirectFault.window }
        guard let title = try read(window, "AXTitle") as? String,
              !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              title.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) && $0.properties.generalCategory != .format })
        else { throw DirectFault.title }
        trace.log("window=\(windows[0].number) pid=\(pid)")
        let document = try read(window, "AXDocument") as? String

        // Browser chrome and form content are different scopes. Never treat
        // an address bar or a tab control as an element of the web page.
        guard let bundle = NSRunningApplication(processIdentifier: pid)?.bundleIdentifier,
              ["com.apple.Safari", "com.apple.TextEdit"].contains(bundle) else { throw DirectFault.window }
        let browser = bundle == "com.apple.Safari"
        var tree = [Node]()
        var parents: [Int?] = [nil]
        var targetIndex = -1
        var visible = DirectContext.Scan(), page = DirectContext.Scan()
        var webURL: String?
        var queue = [(window, !browser)], i = 0
        var webAreas = 0
        var candidate: DirectAX?
        var fields: [(AXUIElement, String)] = []
        let contextRoles: Set<String> = ["AXButton", "AXLink", "AXMenuButton", "AXImage",
                                         "AXStaticText", "AXTextField", "AXTextArea", "AXComboBox",
                                         "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXSlider", "AXSwitch"]
        let roles = writing ? ["AXTextField", "AXTextArea"] : ["AXButton", "AXLink"]
        while i < queue.count {
            guard !Task.isCancelled, ProcessInfo.processInfo.systemUptime < deadline else { throw DirectFault.timeout }
            let (node, inside) = queue[i]
            i += 1
            guard let role = try read(node, "AXRole") as? String else { throw DirectFault.unsupported }
            if browser && role == "AXWebArea" {
                webAreas += 1
                webURL = try address(node)
                guard document?.isEmpty == false || webURL?.isEmpty == false else { throw DirectFault.window }
                guard webAreas == 1 else { throw DirectFault.webArea }
            }
            let childList: [AXUIElement]
            if let raw = try read(node, "AXChildren") {
                guard let children = raw as? [AXUIElement], children.count <= 4000 - queue.count else { throw DirectFault.treeLimit }
                queue.append(contentsOf: children.map { ($0, inside || role == "AXWebArea") })
                parents.append(contentsOf: repeatElement(i-1, count: children.count))
                childList = children
            } else {
                childList = []
            }
            tree.append(Node(id: node, token: CFHash(node), role: role, parent: parents[i-1],
                             web: inside || role == "AXWebArea", children: childList))
            guard role != "AXSecureTextField" else { throw DirectFault.secure }
            if role == "AXTextField" || role == "AXTextArea" || role == "AXComboBox" {
                guard try read(node, "AXSubrole") as? String != "AXSecureTextField" else { throw DirectFault.secure }
            }
            var matchesText = false
            try readText(node, role) { key, text in
                if key == "AXStaticText/AXValue", text == expectedText { matchesText = true }
                visible.add(key, text)
                if inside || role == "AXWebArea" { page.add(key, text) }
            }
            guard inside else { continue }
            if matchesText {
                guard browser, webAreas == 1, evidence == nil else { throw DirectFault.duplicate }
                let frame = try bounds(node)
                guard rect.contains(frame), try hit(node, at: frame) else { throw DirectFault.occluded }
                evidence = DirectTextEvidence(node: node, frame: frame)
            }
            if role == "AXSecureTextField" { throw DirectFault.secure }
            if contextRoles.contains(role) { fields.append((node, role)) }
            guard roles.contains(role) else { continue }
            let labels = try names(node)
            let identifying = Array(labels.prefix(3)) + Array(labels.dropFirst(5))
            guard identifying.first(where: { !$0.isEmpty }) == name else { continue }
            trace.log("candidate=\(CFHash(node)) kind=\(writing ? "field" : "press")")
            guard candidate == nil else { throw DirectFault.duplicate }
            guard try read(node, "AXEnabled") as? Bool == true else { throw DirectFault.disabled }
            let frame = try bounds(node)
            guard rect.contains(frame) || DirectOptions.current.enabled else { throw DirectFault.outside }
            let subrole = try read(node, "AXSubrole") as? String ?? ""
            var old: String?
            if writing {
                var writable = DarwinBoolean(false)
                guard ["", "AXSearchField", "AXStandardTextField"].contains(subrole),
                      !labels.contains(where: DirectCommand.isSensitive),
                      AXUIElementIsAttributeSettable(node, "AXValue" as CFString, &writable) == .success,
                      writable.boolValue, let value = try read(node, "AXValue") as? String,
                      value.utf8.count <= 512 else { throw DirectFault.readOnly }
                old = value
            }
            targetIndex = i-1
            candidate = DirectAX(pid: pid, windowID: windows[0].number, windowFrame: rect, frame: frame,
                                 window: window, element: node, document: document, title: title, subrole: subrole,
                                 role: role, labels: labels, previous: old, targetURL: try address(node))
        }
        // The label read during traversal may be seconds old. Refresh after
        // the last child, including the context and the value being replaced.
        trace.log("nodes=\(tree.count) candidates=\(candidate == nil ? 0 : 1)")
        guard var match = candidate else { throw DirectFault.missing }
        guard ProcessInfo.processInfo.systemUptime < deadline else { throw DirectFault.timeout }
        if DirectOptions.current.enabled {
            if match.role == "AXButton" { match.expanded = try read(match.element, "AXExpanded") as? Bool }
            match.needsScroll = try !rect.contains(match.frame) || !hit(match.element, at: match.frame)
        }
        if expectedText != nil {
            guard browser, webAreas == 1, match.role == "AXButton",
                  DirectCommand.permitsCheckedClick(match.labels),
                  document?.isEmpty == false || webURL?.isEmpty == false else { throw DirectFault.unsupported }
            match.evidence = evidence
        }
        try match.current(app: app)
        match.context = try context(fields)
        match.visible = visible.finish()
        match.webURL = webURL
        match.path = try DirectPath(tree: tree, target: targetIndex)
        return Snapshot(match: match, tree: tree, fields: fields, page: page.finish(), target: targetIndex)
    }

    private static func address(_ node: AXUIElement) throws -> String? {
        guard let raw = try read(node, "AXURL") else { return nil }
        if let url = raw as? URL { return url.absoluteString }
        guard let text = raw as? String else { throw DirectFault.unsupported }
        return text
    }

    // Only the last page pass batches the four text reads. Unsupported and
    // missing values have the same semantics as read(). Never skip an error.
    private static let textKeys = ["AXTitle", "AXDescription", "AXValue", "AXPlaceholderValue"]
    private static func finalText(_ node: AXUIElement, role: String, add: (String,String) -> Void) throws {
        guard DirectOptions.current.enabled else { return try readText(node, role, add: add) }
        guard !Task.isCancelled else { throw DirectFault.cancelled }
        var result: CFArray?
        let status = AXUIElementCopyMultipleAttributeValues(node, textKeys as CFArray, [], &result)
        guard status == .success, let values = result as? [AnyObject], values.count == textKeys.count, !values.contains(where: { $0 is NSNull }) else {
            return try readText(node, role, add: add)
        }
        for (key, raw) in zip(textKeys, values) {
            if CFGetTypeID(raw) == AXValueGetTypeID(), AXValueGetType(raw as! AXValue) == .axError {
                var error = AXError.failure
                guard AXValueGetValue(raw as! AXValue, .axError, &error) else { throw DirectFault.unsupported }
                guard error == .attributeUnsupported || error == .noValue else {
                    throw DirectFault.attribute(key, error.rawValue)
                }
                continue
            }
            if let text = (raw as? String) ?? (raw as? NSAttributedString)?.string, !text.isEmpty {
                guard text.utf8.count <= 16384 else { throw DirectFault.unsupported }
                add(role + "/" + key, text)
            }
        }
    }

    private static func readText(_ node: AXUIElement, _ role: String, add: (String,String) -> Void) throws {
        for key in textKeys {
            let raw = try read(node, key)
            if let text = (raw as? String) ?? (raw as? NSAttributedString)?.string, !text.isEmpty {
                guard text.utf8.count <= 16384 else { throw DirectFault.unsupported }
                add(role + "/" + key, text)
            }
        }
    }

    private static func validate(_ snapshot: Snapshot, trace: DirectTrace, final: Bool,
                                 until limit: TimeInterval) throws {
        guard let path = snapshot.match.path else { throw DirectFault.treeChanged }
        var depths = [Int:Int]()
        var cursor: Int? = snapshot.target
        while let i = cursor {
            depths[i] = depths.count
            cursor = snapshot.tree[i].parent
        }
        var page = DirectContext.Scan()
        for (index,node) in snapshot.tree.enumerated() {
            let depth = depths[index]
            if depth == nil {
                if final && !node.web { continue }
                if !final && (!DirectTrace.enabled || ProcessInfo.processInfo.systemUptime >= limit) { continue }
            }
            guard !Task.isCancelled else { throw DirectFault.cancelled }
            if final && ProcessInfo.processInfo.systemUptime >= limit { throw DirectFault.slowCheck }
            try path.check(node, index: index, depth: depth, final: final, read: {
                let role = try read(node.id, "AXRole") as? String
                let raw = try read(node.id, "AXChildren")
                guard raw == nil || raw is [AXUIElement] else { throw DirectFault.unsupported }
                let children = raw as? [AXUIElement] ?? []
                guard children.count <= 4000 else { throw DirectFault.treeLimit }
                return (role, children)
            }, log: { trace.log($0) })
            if node.role == "AXWebArea", try address(node.id) != snapshot.match.webURL {
                throw DirectFault.window
            }
            if final && node.web {
                try finalText(node.id, role: node.role) { page.add($0, $1) }
            }
        }
        if final && page.finish() != snapshot.page { throw DirectFault.contextChanged }
    }

    static func find(_ command: DirectCommand, pid: pid_t, trace: DirectTrace) throws -> DirectAX {
        var start = ProcessInfo.processInfo.systemUptime
        func lap(_ name: String) {
            let end = ProcessInfo.processInfo.systemUptime
            trace.log("step=\(name) elapsed_us=\(Int((end-start)*1_000_000))")
            start = end
        }
        let deadline = start + 6
        let first = try snapshot(command, pid: pid, trace: trace, deadline: deadline)
        lap("snapshot")
        try validate(first, trace: trace, final: false, until: min(deadline, ProcessInfo.processInfo.systemUptime + 0.1))
        lap("path")
        let started = ProcessInfo.processInfo.systemUptime
        let limit = min(deadline, started + 0.5)
        func refresh() throws -> Snapshot {
            let next = try snapshot(command, pid: pid, trace: trace, deadline: limit)
            guard first.match == next.match else { throw next.match.difference(from: first.match) }
            guard let old = first.match.context, let new = next.match.context,
                  new.verified(against: old, document: next.match.document, elapsed: ProcessInfo.processInfo.systemUptime - started)
            else { throw DirectFault.contextChanged }
            return next
        }
        var second = try refresh()
        lap("refresh")
        do { try validate(second, trace: trace, final: true, until: limit) }
        catch DirectFault.treeChanged {
            // One read-only retry, still bound to the original approval and deadline.
            second = try refresh()
            try validate(second, trace: trace, final: true, until: limit)
        }
        lap("page")
        let match = second.match
        try directFinalCheck(expected: match.context, read: { try context(second.fields) }, path: {
            try validate(second, trace: trace, final: false, until: 0)
        }, current: {
            try match.current(app: AXUIElementCreateApplication(pid))
        })
        lap("context_path_hit")
        let now = ProcessInfo.processInfo.systemUptime
        guard now < limit else { throw DirectFault.slowCheck }
        trace.log("validation_ms=\(Int((now - started) * 1000))")
        return match
    }

    private func current(app: AXUIElement) throws {
        guard let focused = try Self.read(app, "AXFocusedWindow"), CFEqual(focused, window),
              try Self.bounds(window) == windowFrame,
              try Self.read(window, "AXTitle") as? String == title,
              try Self.read(window, "AXDocument") as? String == document else { throw DirectFault.window }
        guard try Self.address(element) == targetURL, try Self.bounds(element) == frame,
              try Self.read(element, "AXEnabled") as? Bool == true,
              try Self.read(element, "AXRole") as? String == role,
              (try Self.read(element, "AXSubrole") as? String ?? "") == subrole,
              try Self.names(element) == labels else { throw DirectFault.changed }
        if let evidence {
            guard try Self.read(evidence.node, "AXRole") as? String == "AXStaticText",
                  try Self.bounds(evidence.node) == evidence.frame,
                  try Self.hit(evidence.node, at: evidence.frame) else { throw DirectFault.changed }
        }
        if let previous {
            guard try Self.read(element, "AXValue") as? String == previous else { throw DirectFault.valueChanged }
        }
        if DirectOptions.current.enabled && role == "AXButton" {
            guard try Self.read(element, "AXExpanded") as? Bool == expanded else { throw DirectFault.changed }
        }
        let shown = try windowFrame.contains(frame) && Self.hit(element, at: frame)
        guard shown != needsScroll else { throw DirectFault.occluded }
        guard !Task.isCancelled else { throw DirectFault.cancelled }
    }

    func difference(from original: DirectAX) -> DirectFault {
        if pid != original.pid || windowID != original.windowID || !CFEqual(window, original.window)
            || document != original.document || title != original.title || windowFrame != original.windowFrame {
            return .window
        }
        if targetURL != original.targetURL || path != original.path || !CFEqual(element, original.element) || frame != original.frame || labels != original.labels
            || role != original.role || subrole != original.subrole { return .changed }
        if needsScroll != original.needsScroll || expanded != original.expanded { return .changed }
        if previous != original.previous { return .valueChanged }
        if visible != original.visible || webURL != original.webURL || context != original.context { return .contextChanged }
        return .expired
    }

    static func activeElement(pid: pid_t) throws -> AXUIElement {
        let app = AXUIElementCreateApplication(pid)
        guard let active = try Self.read(app, "AXFocusedUIElement"),
              CFGetTypeID(active) == AXUIElementGetTypeID() else { throw DirectFault.focus }
        return active as! AXUIElement
    }

    @MainActor func requestFocus() -> AXError {
        guard !needsScroll, previous != nil, NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else {
            return .invalidUIElement
        }
        return AXUIElementSetAttributeValue(element, "AXFocused" as CFString, kCFBooleanTrue)
    }

    // Never read another field after a navigation or a change to a secure role.
    func verifyValue(_ expected: String) throws -> Bool {
        let app = AXUIElementCreateApplication(pid)
        guard previous != nil, let active = try Self.read(app, "AXFocusedWindow"),
              CFEqual(active, window), try Self.read(window, "AXDocument") as? String == document,
              try Self.read(window, "AXTitle") as? String == title,
              try Self.read(element, "AXRole") as? String == role,
              (try Self.read(element, "AXSubrole") as? String ?? "") == subrole,
              try Self.names(element) == labels, CFEqual(try Self.activeElement(pid: pid), element) else { throw DirectFault.changed }
        return try Self.read(element, "AXValue") as? String == expected
    }

    @MainActor func perform(_ command: DirectCommand) -> AXError {
        guard !needsScroll, NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { return .invalidUIElement }
        switch command {
        case .pressAndCheck:
            guard DirectOptions.current.enabled, role == "AXButton", previous == nil,
                  evidence == nil else { return .illegalArgument }
            return AXUIElementPerformAction(element, "AXPress" as CFString)
        case .press where previous == nil:
            return AXUIElementPerformAction(element, "AXPress" as CFString)
        case .fill(_, let value) where previous != nil:
            return AXUIElementSetAttributeValue(element, "AXValue" as CFString, value as CFString)
        default: return .illegalArgument
        }
    }
}
