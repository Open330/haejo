// Reference data for tests/test_live_quick_read.py; never edited to follow the helper.
// The ordinary observation walk as it was before Live's quick read: three verbatim
// pieces of helper/HaejoHelper.swift (Git blob 4e75dea977bdd57dad369bf6b72edad773423095),
// between the marker lines the test cuts the current helper at.
func walk(_ el: AXUIElement, depth: Int, out: inout [String],
          elements: inout [AXUIElement], visited: inout Int,
          truncated: inout Bool, nodeLimit: Int = maxTreeNodes,
          deferred: ((AXUIElement, Int) -> Void)? = nil,
          metrics: ObservationReadMetrics? = nil, reveal: ObservationRevealScan? = nil,
          strictRead: ((ObservationNodeSnapshot?) -> Bool)? = nil,
          selectedByParent: Bool = false) {
    // strictRead (live only): what this walk cannot see makes it truncated.
    if depth > 25 { reveal?.complete = false; if strictRead != nil { truncated = true }; return }
    if visited >= min(maxTreeNodes, nodeLimit) {
        reveal?.complete = false
        if let deferred { deferred(el, depth) } else { truncated = true }
        return
    }
    // A table can list the same cell under its row and again under its
    // column (react-day-picker in Safari, 2026-10-29): one element, two tree
    // lines, and a unique selector became target_ambiguous. Each element is
    // shown once, where it is first reached.
    if walkSeen?.contains(el) == true { return }
    walkSeen?.insert(el)
    visited += 1
    metrics?.packetAttempts += 1
    let packetStart = DispatchTime.now().uptimeNanoseconds
    let snapshot = ObservationNodeSnapshot(el)
    metrics?.packetNanos += DispatchTime.now().uptimeNanoseconds &- packetStart
    if snapshot == nil { metrics?.packetFallbacks += 1 }
    if let strictRead, strictRead(snapshot) { truncated = true }
    let role = snapshot.map { $0.string(kAXRoleAttribute as String) ?? "?" }
        ?? str(el, kAXRoleAttribute as String) ?? "?"
    let quoteValues = role == kAXWindowRole as String || role == "AXWebArea" || role == "AXLink"
    var text = snapshot?.label(role:role,quoteValues:quoteValues)
        ?? label(el,quoteValues:quoteValues)
    // A window says which file it shows, so an agent can name that file
    // (textedit_save needs the absolute path; the title is only a name).
    // file:// only, decoded and composed; anything else is not shown.
    let document = snapshot.map { $0.string("AXDocument") } ??
        (role == kAXWindowRole as String ? str(el, "AXDocument") : nil)
    if role == kAXWindowRole as String, let doc = document,
       let path = documentURLSyntaxPath(doc), !path.hasPrefix("/.file/") {
        if let encoded=quotedLabelValue(path.precomposedStringWithCanonicalMapping) {
            text += (text.isEmpty ? "" : ", ") + "Document: \(encoded)"
        }
    }
    if ["AXWebArea", "AXLink"].contains(role),
       let url = (snapshot?.value("AXURL") as? URL) ?? (attr(el, "AXURL") as? URL) {
        let doc = url.absoluteString
        if doc.count <= 2048,
              doc.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil,
              let parts = URLComponents(string: doc),
              let scheme = parts.scheme?.lowercased(), ["http", "https"].contains(scheme),
              doc.lowercased().hasPrefix(scheme + "://"),
              let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil,
              let encoded = quotedLabelValue(doc) {
            // Safari exposes the page URL as NSURL on WebArea, independently
            // of the editable address bar. Preserve identity without truncation.
            text += (text.isEmpty ? "" : ", ") + "URL: \(encoded)"
        }
    }
    if interactableRoles.contains(role) || !text.isEmpty {
        let idx = elements.count
        elements.append(el)
        let enabled = snapshot.map { ($0.value(kAXEnabledAttribute as String) as? Bool) ?? true }
            ?? (attr(el, kAXEnabledAttribute as String) as? Bool) ?? true
        // AXSelected is how a chosen button in a set says so (System
        // Settings' Light / Dark / Auto); shown like [disabled] (2026-10-09).
        // A list can hold the selection itself, its items never saying
        // AXSelected (Finder's column view, 2026-10-23: a selected file read
        // as unselected, so a correct selection looked like a failure). The
        // item is often an unlabeled group, so its labeled contents say it.
        let selected = selectedByParent || (snapshot.map { ($0.value(kAXSelectedAttribute as String) as? Bool) == true }
            ?? ((attr(el, kAXSelectedAttribute as String) as? Bool) == true))
        let short = role.hasPrefix("AX") ? String(role.dropFirst(2)) : role
        metrics?.secondaryActionReads += 1
        let actionStart = DispatchTime.now().uptimeNanoseconds
        let extra = secondaryActionsOf(el)
        metrics?.secondaryActionNanos += DispatchTime.now().uptimeNanoseconds &- actionStart
        // "  Secondary Actions: …" when there is no label before it, so the
        // role token never carries a comma ("Cell," matched nothing).
        let actions = extra.isEmpty ? ""
            : (text.isEmpty ? "  " : ", ") + "Secondary Actions: " + extra.map { String($0.dropFirst(2)) }
                                             .joined(separator: ", ")
        out.append(String(repeating: "  ", count: depth) + "\(idx) \(short)"
                   + (text.isEmpty ? "" : "  \(text)") + (enabled ? "" : " [disabled]")
                   + (selected ? " [selected]" : "") + actions)
    }
    let children = snapshot.map { ($0.value(kAXChildrenAttribute as String) as? [AXUIElement]) ?? [] }
        ?? (attr(el, kAXChildrenAttribute as String) as? [AXUIElement]) ?? []
    let chosen = role == "AXList" ? (attr(el, "AXSelectedChildren") as? [AXUIElement]) ?? [] : []
    for child in children.prefix(maxChildrenPerNode) {
        walk(child, depth: depth + 1, out: &out, elements: &elements,
             visited: &visited, truncated: &truncated, nodeLimit: nodeLimit, deferred: deferred, metrics: metrics, reveal: reveal,
             strictRead: strictRead, selectedByParent: selectedByParent || chosen.contains(child))
    }
    if children.count > maxChildrenPerNode {
        truncated = true
        // Remember exactly what was skipped, so an explicit continuation can
        // read it later. O(1) here; nothing beyond the cap is read now.
        observationOmission?(.children(parent: el, start: maxChildrenPerNode, count: children.count,
                                       firstSkipped: children[maxChildrenPerNode], depth: depth + 1))
        var revealed = 0
        if let reveal {
            for child in children.dropFirst(maxChildrenPerNode) {
                guard visited < min(maxTreeNodes, nodeLimit) else { reveal.complete = false; break }
                guard reveal.available else { break }
                if reveal.matches(child) {
                    let before = visited
                    walk(child, depth: depth + 1, out: &out, elements: &elements,
                         visited: &visited, truncated: &truncated, nodeLimit: nodeLimit,
                         deferred: deferred, metrics: metrics, reveal: reveal, strictRead: strictRead,
                         selectedByParent: selectedByParent || chosen.contains(child))
                    if visited > before { revealed += 1; reveal.revealed += 1 }
                }
            }
        }
        out.append(String(repeating: "  ", count: depth + 1)
                   + "… (\(children.count - maxChildrenPerNode)개 더 있음"
                   + (revealed > 0 ? "; 찾는 항목 \(revealed)개 표시" : "") + ")")
    }
    if role == kAXWindowRole as String {
        for key in ["AXCloseButton","AXMinimizeButton","AXZoomButton"] {
            if let control=windowControlElement(el,key), !elements.contains(control) {
                walk(control,depth:depth+1,out:&out,elements:&elements,visited:&visited,
                     truncated:&truncated,nodeLimit:nodeLimit,deferred:deferred,metrics:metrics,reveal:reveal,
                     strictRead:strictRead)
            }
        }
    }
}

/// What an observation left unread, for one explicit continuation page.
enum ObservationOmission

func observe(_ target:
    let strictRead: ((ObservationNodeSnapshot?) -> Bool)? = strictTraversal ? observationStrictReadFailed : nil
    var lines: [String] = []
    var elements: [AXUIElement] = []
    var visited = 0
    walkSeen = []
    defer { walkSeen = nil }
    let metrics = ObservationReadMetrics()
    let revealScan = reveal.map { ObservationRevealScan($0) }
    var truncated = windows.count > maxTreeNodes
    if truncated { revealScan?.complete = false }
    // A large first window must not hide every later window, including a
    // file chooser. Divide the remaining budget among remaining windows so
    // later roots AND controls can be read. Resume suspended frontiers with
    // leftover budget; never reread a visited node. Window blocks stay ordered,
    // while their observation-local indices may be non-monotonic after resuming.
    let windowCount = min(windows.count, maxTreeNodes)
    var blocks: [[String]] = []
    var frontiers: [[(AXUIElement, Int)]] = []
    var partial: [Bool] = []
    let front = windows.prefix(windowCount).map {
        (attr($0, "AXMain") as? Bool) == true || (attr($0, "AXFocused") as? Bool) == true
    }
    // With no front window known, every window keeps its hints.
    let hinted = front.contains(true) ? front : front.map { _ in true }
    defer { readSecondaryActions = true; observationOmission = nil }
    var omitted: [[ObservationOmission]] = Array(repeating: [], count: windowCount)
    for (position, w) in windows.prefix(windowCount).enumerated() {
        readSecondaryActions = hinted[position]
        observationOmission = { omitted[position].append($0) }
        var block: [String] = []
        var pending: [(AXUIElement, Int)] = []
        var windowTruncated = false
        // The front window is where the person works: with many windows an
        // equal share left it ~86 nodes in a 29-window Finder (rc.7), so a
        // column view's files fell outside the tree. It gets at least half of
        // what remains; later windows still share the rest for their roots.
        let share = (maxTreeNodes - visited) / (windowCount - position)
        let windowBudget = front.contains(true) && front[position]
            ? max(share, (maxTreeNodes - visited) / 2) : share
        walk(w, depth: 0, out: &block, elements: &elements,
             visited: &visited, truncated: &windowTruncated,
             nodeLimit: visited + windowBudget, deferred: { pending.append(($0, $1)) },metrics:metrics,reveal:revealScan,
             strictRead: strictRead)
        blocks.append(block); frontiers.append(pending); partial.append(windowTruncated)
    }
    // Leftover budget resumes the front window first.
    let resumeOrder = (0..<windowCount).filter { front[$0] } + (0..<windowCount).filter { !front[$0] }
    for position in resumeOrder where visited < maxTreeNodes {
        let pending = frontiers[position]
        frontiers[position] = []
        var block = blocks[position]
        var unfinished: [(AXUIElement, Int)] = []
        var windowTruncated = partial[position]
        readSecondaryActions = hinted[position]
        observationOmission = { omitted[position].append($0) }
        for (node, depth) in pending {
            walk(node, depth: depth, out: &block, elements: &elements,
                 visited: &visited, truncated: &windowTruncated,
                 deferred: { unfinished.append(($0, $1)) },metrics:metrics,reveal:revealScan,
                 strictRead: strictRead)
        }
        blocks[position] = block; frontiers[position] = unfinished; partial[position] = windowTruncated
    }
    for (position, w) in windows.prefix(windowCount).enumerated() {
        var block = blocks[position]
        // Mark the frontmost window, exactly as the Python driver does. The two
        // must produce the same tree for the same app, or a recipe that scopes
        // to the front window silently matches nothing under one of them.
        if !block.isEmpty,
           (attr(w, "AXMain") as? Bool) == true || (attr(w, "AXFocused") as? Bool) == true {
            block[0] += " [focused]"
        }
        if partial[position] || !frontiers[position].isEmpty {
            truncated = true
            block.append("  … (창별 관측이 잘렸습니다)")
        }
        lines.append(contentsOf: block)
    }
    let obsID =
    let selectsStart = DispatchTime.now().uptimeNanoseconds
    let selectLines = lines.joined(separator: "\n").split(separator: "\n").compactMap { line -> Int? in
        let words = line.split(separator: " ", maxSplits: 2)
        guard words.count >= 2, ["PopUpButton", "ComboBox"].contains(String(words[1])) else { return nil }
        return Int(words[0])
    }
    reply["custom_selects"] = customSelects(p, elements, obsID: obsID, candidates: selectLines)
    reply["observation_timing_ms"]
