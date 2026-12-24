// Test-only helper end for tests/test_live_scroll_wire.py (Live vertical scroll).
//
// Compiled with the REAL helper/LiveDirective.swift and the helper's own
// `helperCapabilities` literal (which advertises live.scroll_v1). Every frame
// goes, untouched, through the real HaejoLiveConnection.admit (flag intact at
// entry) and the real HaejoLiveContext.route. The glue mirrors HaejoHelper's
// `liveObserve` scroll branch, `liveScrollSnapshot` and `liveScrollAct`, and
// calls the real HaejoLiveScroll.observe / settle / snapshot / reply,
// HaejoLiveGuard, HaejoLiveScroll.examine / binding / ordinary / perform and
// HaejoLiveDispatch.reply.
//
// Only two things are synthetic: an in-memory accessibility model (Node =
// Int: an app, its pinned window, filler rows, the main scroll area, its
// vertical bar with AXEnabled and web area, the app's own hit and the whole
// screen's hit) given to the real code as a HaejoLiveScroll.Reader, and the
// bar's write recorder, whose one read back is judged by the real
// HaejoLiveScroll.readBackPosition. The walk's typed AXScrollArea indices
// (index 17 kept) go to HaejoLiveScroll.observe(areas:count:...), nil when
// the walk was not complete.
// Negative-only injections: dropping live.scroll_v1 from the pong, a
// malformed reply AFTER the real code built it, and hold points.
// No AX, app, screen, pointer, key, wheel, microphone or network is touched.
//
// argv: <socket fd> <bundle> <pid> <window id> <advertise scroll 1|0>
// stdin/stdout: JSON-line control from the test.

import ApplicationServices
import CoreGraphics
import Foundation

signal(SIGPIPE, SIG_IGN)
let argv = CommandLine.arguments
let socketFD = Int32(argv[1])!
let bundle = argv[2]
let targetPID = Int32(argv[3])!
let windowID = UInt32(argv[4])!
let advertised = argv[5] == "1"
let processStart = 1234.5
let foreignPID: Int32 = 777

func emit(_ value: Any) {
    var data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    data.append(0x0A)
    FileHandle.standardOutput.write(data)
}

func tag(_ raw: Any?) -> String {
    guard let raw else { return "absent" }
    if CFGetTypeID(raw as CFTypeRef) == CFBooleanGetTypeID() { return "bool" }
    if let number = raw as? NSNumber { return CFNumberIsFloatType(number as CFNumber) ? "float" : "int" }
    if raw is String { return "string" }
    return "other"
}

func rect(_ value: Any?) -> CGRect? {
    guard let v = value as? [Int], v.count == 4 else { return nil }
    return CGRect(x: v[0], y: v[1], width: v[2], height: v[3])
}

// MARK: - The synthetic accessibility model

enum N {
    static let app = 1, window = 2, area = 10, bar = 11, web = 12, horizontal = 13, second = 14, outer = 15
    static let otherApp = 60, popover = 61
}

final class Scene: @unchecked Sendable {
    let lock = NSLock()
    var windowFrame = CGRect(x: 100, y: 80, width: 800, height: 600)
    var areaFrame = CGRect(x: 100, y: 120, width: 800, height: 560)
    var areaNode = N.area                  // another node: the same place, another area
    var position = 420                     // the bar's AXValue in thousandths
    var page = "http://127.0.0.1:8765/long"
    var layout = "ready"                   // the structure the real code judges
    var barEnabled: Bool? = true           // the vertical bar's AXEnabled; nil: not a boolean
    var appHit = "area"                    // the app's own hit: area | none | other | popover | absent
    var systemHit = "area"                 // the whole screen's hit: area | none | other
    var readFails = false                  // the one read back gets no value
    var areasList = ""                     // negative only: an illegal published area list
    var advertise = advertised
    var writeMode = "land"                 // land | drift | stuck | fail | moved
    var armed: [String: Any]? = nil        // applied at the act's entry
    var armedAfterGuard: [String: Any]? = nil  // applied after the first fresh recheck passed
    var corrupt: String? = nil             // the next dedicated reply, malformed after it was built
    var foodValue = "18000"
    var frames: [[String: Any]] = []
    var raw: [String] = []
    var replies: [[String: Any]] = []
    var refusals: [String] = []
    var writes: [Int] = []
    var outcomes: [String] = []
    var projections: [[String: Any]] = []
    var rechecks = 0
    var readbacks: [Int] = []              // what the one read back returned (-1: nil)
    var scrollObservations: [[String: Any]] = []
    var ordinaryActs = 0
    var snapshotHeld = false

    var foreground: Bool { layout != "not_front" && layout != "hidden" }
    var onScreen: Bool { layout != "hidden" }
    /// Direct children of the area a native list view has besides its bars (over the old cap of 40).
    var extraChildren: [Int] { layout == "many_children" ? Array(200..<250) : [] }

    /// The strict walk, in observation order: index -> node.
    func walk() -> [(node: Int, role: String)] {
        var out: [(Int, String)] = [(N.window, "Window")]
        for i in 1...16 { out.append((100 + i, "StaticText")) }
        out.append((areaNode, "ScrollArea"))                   // index 17
        out.append((N.bar, "ScrollBar"))                       // index 18
        out.append((N.web, "WebArea"))                         // index 19
        if layout == "ambiguous" { out.append((N.second, "ScrollArea")) }
        for child in extraChildren { out.append((child, "StaticText")) }
        return out
    }

    func role(_ node: Int) -> String? {
        switch node {
        case N.app: return "AXApplication"
        case N.window: return "AXWindow"
        case areaNode, N.second, N.outer: return "AXScrollArea"
        case N.bar, N.horizontal: return "AXScrollBar"
        case N.web: return "AXWebArea"
        case N.otherApp: return "AXWindow"
        case N.popover: return "AXPopover"
        default: return (node > 100 && node <= 116) || extraChildren.contains(node) ? "AXStaticText" : nil
        }
    }

    func parent(_ node: Int) -> HaejoLiveAncestry.Up<Int> {
        switch node {
        case N.app: return .top
        case N.window, N.popover: return .parent(N.app)
        case areaNode: return .parent(layout == "nested" ? N.outer : N.window)
        case N.outer, N.second: return .parent(N.window)
        case N.bar, N.web, N.horizontal: return .parent(areaNode)
        case N.otherApp: return .top
        default:
            if extraChildren.contains(node) { return .parent(areaNode) }
            return node > 100 && node <= 116 ? .parent(N.window) : .failed
        }
    }

    func frame(_ node: Int) -> CGRect? {
        switch node {
        case N.window: return windowFrame
        case areaNode, N.second, N.outer: return areaFrame
        case N.bar: return CGRect(x: areaFrame.maxX - 15, y: areaFrame.minY, width: 15, height: areaFrame.height)
        case N.horizontal: return CGRect(x: areaFrame.minX, y: areaFrame.maxY - 15, width: areaFrame.width, height: 15)
        case N.web: return areaFrame
        default: return nil
        }
    }

    func children(_ node: Int) -> [Int]? {
        guard node == areaNode else { return [] }
        return extraChildren + (layout == "none" ? [N.horizontal, N.web] : [N.horizontal, N.bar, N.web])
    }

    func bar(_ node: Int) -> HaejoLiveScroll.BarRead {
        var read = HaejoLiveScroll.BarRead()
        read.orientation = node == N.bar ? HaejoLiveScroll.vertical : HaejoLiveScroll.horizontal
        read.value = NSNumber(value: Double(node == N.bar ? position : 0) / 1000) as CFTypeRef
        read.settable = node != N.bar || layout != "unreadable"
        read.frame = frame(node)
        read.enabled = node == N.bar ? barEnabled : false
        return read
    }

    func owner(_ node: Int) -> Int32? { node == N.otherApp ? foreignPID : targetPID }

    /// What the whole screen says is on top at a point: the page, or what covers it.
    func hit(_ point: CGPoint) -> Int? {
        if layout == "covered" { return N.otherApp }
        if layout == "popover" { return N.popover }
        switch systemHit {
        case "none": return nil
        case "other": return N.otherApp
        default: return N.web
        }
    }

    /// The target app's own answer at a point (asked first, bounded per call).
    func ownHit(_ point: CGPoint) -> Int? {
        if layout == "popover" { return N.popover }
        switch appHit {
        case "none": return nil
        case "other": return N.otherApp
        case "popover": return N.popover
        default: return N.web
        }
    }

    func reader() -> HaejoLiveScroll.Reader<Int> {
        let ancestry = HaejoLiveAncestry.Reader<Int>(
            step: { node, _ in (self.role(node), self.parent(node)) },
            isWindow: { $0 == N.window },
            same: { $0 == $1 },
            identity: { $0 },
            page: { node, _ in node == N.web ? self.page : nil },
            frame: { node, _ in self.frame(node) })
        return HaejoLiveScroll.Reader<Int>(
            ancestry: ancestry.memoized(),
            area: { node, _ in (self.role(node), self.frame(node)) },
            children: { node, _ in self.children(node) },
            bar: { node, _ in self.bar(node) },
            owner: { self.owner($0) },
            hit: { point, _ in self.hit(point) },
            appHit: appHit == "absent" ? nil : { point, _ in self.ownHit(point) })
    }

    func scope(frontAfter: Bool = true) -> HaejoLiveScope {
        HaejoLiveScope(bundle: bundle, pid: targetPID, start: processStart, windowID: windowID, windowFrame: windowFrame,
                       frontPID: foreground ? targetPID : foreignPID, onScreen: onScreen, windowFront: foreground)
    }

    func ordinaryElements() -> [(index: Int, facts: HaejoLiveFacts)] {
        var field = HaejoLiveFacts(); field.role = "AXTextField"; field.description = "식비 금액"
        field.identifier = "haejo-live-food-amount"; field.frame = CGRect(x: 400, y: 280, width: 160, height: 28)
        field.enabled = true; field.valueSettable = true; field.value = foodValue
        return [(index: 0, facts: field)]
    }

    func apply(_ change: [String: Any]) {
        if let value = change["layout"] as? String { layout = value }
        if let value = change["position"] as? Int { position = value }
        if let value = rect(change["frame"]) { areaFrame = value }
        if let value = change["page"] as? String { page = value }
        if change["another_area"] as? Bool == true { areaNode = 20 }
        if let value = change["advertise"] as? Bool { advertise = value }
        if let value = change["mode"] as? String { writeMode = value }
        if change.keys.contains("bar_enabled") { barEnabled = change["bar_enabled"] as? Bool }
        if let value = change["app_hit"] as? String { appHit = value }
        if let value = change["system_hit"] as? String { systemHit = value }
        if let value = change["read_fails"] as? Bool { readFails = value }
        if let value = change["areas"] as? String { areasList = value }
    }
}

let scene = Scene()
/// The helper's own stop (abortState), apart from scene.lock: the guard reads it mid-act.
let stopLock = NSLock()
nonisolated(unsafe) var stopFlag = false
func helperStopped() -> Bool { stopLock.lock(); defer { stopLock.unlock() }; return stopFlag }
let connection = HaejoLiveConnection(epochs: HaejoLiveEpochs())
// As HaejoHelper's globals after the strict walk.
var latestObsID: String? = nil
var latestNodes: [Int] = []
var observationCount = 0

func pong() -> [String: Any] {
    // The helper's own literal; only the negative case takes the scroll capability away.
    let caps = scene.advertise ? helperCapabilities : helperCapabilities.filter { $0 != HaejoLiveScroll.capability }
    return ["type": "pong", "trusted": true, "capabilities": caps,
            "helper_process": ["pid": Int(getpid()), "start_time": 1000.25]]
}

/// As the helper's per-request `disconnected()`: hang-up, error or orderly EOF.
func peerGone() -> Bool {
    var channel = pollfd(fd: socketFD, events: 0, revents: 0)
    _ = poll(&channel, 1, 0)
    if channel.revents & Int16(POLLHUP | POLLERR | POLLNVAL) != 0 { return true }
    var byte: UInt8 = 0
    return recv(socketFD, &byte, 1, MSG_PEEK | MSG_DONTWAIT) == 0
}

// MARK: - liveObserve (mirrors HaejoHelper)

func liveObserve(_ msg: [String: Any], _ request: HaejoLiveRequest) -> [String: Any] {
    connection.snapshot = nil
    let target = msg["target"] as? String ?? ""
    guard target == bundle, request.pid == targetPID, connection.windowID == Int(windowID) else {
        return HaejoLive.refusal("live_scope_unavailable")
    }
    guard connection.pin(start: processStart) else {
        connection.invalidate()
        return HaejoLive.refusal("live_scope_changed")
    }
    observationCount += 1
    let obsID = "scroll-wire-obs-\(observationCount)"
    latestObsID = obsID
    let walk = scene.walk()
    latestNodes = walk.map { $0.node }
    let walkComplete = scene.layout != "incomplete"
    guard request.scroll else {
        let snapshot = HaejoLiveSnapshotBuilder.build(epoch: request.epoch, obsID: obsID, scope: scene.scope(),
                                                      elements: scene.ordinaryElements(), complete: true)
        connection.snapshot = snapshot
        return snapshot.reply(target: target)
    }
    // liveScrollSnapshot
    let clock = { ProcessInfo.processInfo.systemUptime }
    let deadline = clock() + HaejoLive.readSeconds
    let nodes = latestNodes
    // Every AXScrollArea the complete walk published, by its typed index, ascending; nil: incomplete.
    var areas: [Int]? = walkComplete ? walk.indices.filter { walk[$0].role == "ScrollArea" } : nil
    switch scene.areasList {                // negative only: a list no collector may publish
    case "duplicate": areas = [17, 17]
    case "descending": areas = [17, 16]
    case "past_count": areas = [17, nodes.count]
    case "negative": areas = [-1, 17]
    default: break
    }
    let read = HaejoLiveScroll.observe(areas: areas, count: nodes.count, foreground: scene.foreground && scene.onScreen,
                                       node: { nodes[$0] }, window: scene.windowFrame, pid: targetPID,
                                       reader: scene.reader(), now: clock, deadline: deadline,
                                       stopped: { helperStopped() })
    let status = HaejoLiveScroll.settle(read.status, sameWalk: latestObsID == obsID,
                                        foreground: scene.foreground && scene.onScreen,
                                        inTime: clock() <= deadline && !helperStopped())
    let snapshot = HaejoLiveScroll.snapshot(epoch: request.epoch, obsID: obsID, scope: scene.scope(), status: status,
                                            facts: read.facts)
    connection.snapshot = snapshot
    var reply = snapshot.reply(target: target)
    scene.scrollObservations.append(["obs_id": obsID, "status": status.rawValue, "position": scene.position,
                                     "binding": snapshot.scroll?.binding ?? ""])
    if let corruption = scene.corrupt, var live = reply["live"] as? [String: Any],
       var block = live["scroll"] as? [String: Any] {
        scene.corrupt = nil
        switch corruption {
        case "extra_key": block["label"] = "본문"
        case "float_index": block["index"] = 17.5
        case "bool_position": block["position"] = true
        case "short_binding": block["binding"] = "abc"
        case "complete_true": live["complete"] = true
        case "items": live["items"] = [["index": 0]]
        default: break
        }
        live["scroll"] = block
        if corruption == "no_block" { live["scroll"] = nil }
        reply["live"] = live
    }
    return reply
}

// MARK: - liveScrollAct (mirrors HaejoHelper)

let holdLock = NSLock()
nonisolated(unsafe) var holdAt: String? = nil     // "recheck" | "write"
let holdReached = DispatchSemaphore(value: 0)
let holdRelease = DispatchSemaphore(value: 0)

func holdPoint(_ name: String) {
    holdLock.lock()
    let hold = holdAt == name
    if hold { holdAt = nil }
    holdLock.unlock()
    if hold {
        scene.lock.unlock()                 // the control side may look while paused
        holdReached.signal(); holdRelease.wait()
        scene.lock.lock()
    }
}

func liveScrollAct(_ msg: [String: Any], _ request: HaejoLiveRequest) -> [String: Any] {
    guard let action = request.action, case .scrollVertical(let index, let to) = action, let binding = request.binding,
          let obsID = msg["obs_id"] as? String, msg["target"] as? String == bundle else {
        return HaejoLive.refusal("live_action_not_allowed")
    }
    func refused(_ code: String) -> [String: Any] {
        HaejoLiveDispatch.reply(action, epoch: request.epoch, obsID: obsID, outcome: "not_started", error: code)
    }
    let snapshotNow = connection.snapshot
    defer { connection.snapshot = nil }
    guard let snapshot = snapshotNow, snapshot.epoch == request.epoch, snapshot.obsID == obsID,
          obsID == latestObsID, latestNodes.indices.contains(index) else { return refused("live_observation_stale") }
    guard !snapshot.complete, snapshot.items.isEmpty, let block = snapshot.scroll, block.ready,
          let seen = block.facts, seen.index == index, block.binding == binding else {
        return refused("live_binding_mismatch")
    }
    guard msg["click_deadline_uptime"] == nil, msg["expect"] == nil else { return refused("live_request_invalid") }
    guard HaejoLiveScroll.legal(from: seen.position, to: to) else { return refused("live_scroll_target_invalid") }
    let areaNode = latestNodes[index]
    if let change = scene.armed { scene.apply(change); scene.armed = nil }
    let clock = { ProcessInfo.processInfo.systemUptime }
    var freshBar: Int? = nil
    let guardrail = HaejoLiveGuard(
        stopped: { helperStopped() },
        callerGone: { peerGone() },
        expired: { connection.expired },
        currentEpoch: { connection.currentEpoch },
        observationCurrent: { latestObsID == obsID && latestNodes.indices.contains(index) && latestNodes[index] == areaNode },
        scopeCurrent: { connection.windowID == Int(windowID) && connection.processStart == processStart },
        foreground: { scene.foreground },
        freshBinding: {
            scene.rechecks += 1
            holdPoint("recheck")
            freshBar = nil
            let deadline = clock() + HaejoLive.recheckSeconds
            guard let windowNow = HaejoLiveGuard.window(N.window, read: { node, _ in scene.frame(node) },
                                                        observed: snapshot.scope.windowFrame, now: clock,
                                                        deadline: deadline, stopped: { helperStopped() }) else { return nil }
            var now = snapshot.scope
            now.windowFrame = windowNow
            now.frontPID = scene.foreground ? targetPID : foreignPID
            now.windowFront = scene.foreground
            now.onScreen = scene.onScreen
            guard now.foreground, now.onScreen else { return nil }
            // The node the observation addressed, read again (another area is not it).
            let node = scene.areaNode == areaNode ? areaNode : -1
            let read = HaejoLiveScroll.examine(index: index, node: node, window: windowNow, pid: now.pid,
                                               reader: scene.reader(), now: clock, deadline: deadline,
                                               stopped: { helperStopped() })
            guard read.status == .ready, let facts = read.facts, let bar = read.bar, facts.position == seen.position,
                  !helperStopped(), clock() <= deadline else { return nil }
            let fresh = HaejoLiveScroll.binding(epoch: request.epoch, scope: now, facts: facts)
            // Only a bar that binds exactly as approved may be addressed.
            freshBar = fresh == binding ? bar : nil
            return fresh
        })
    func recheck() -> String? { guardrail.problem(epoch: request.epoch, binding: binding) }
    if let problem = recheck() { return refused(problem) }
    // HaejoHelper hands this projection to the ordinary `act` gates; only it may reach liveDispatch.
    let projection = HaejoLiveScroll.ordinary(index: index, from: seen.position, to: to)
    scene.projections.append(projection)
    guard HaejoLiveScroll.isOrdinaryProjection(projection) else { return refused("live_action_not_allowed") }
    if let change = scene.armedAfterGuard { scene.apply(change); scene.armedAfterGuard = nil }
    var written: Int? = nil
    let io = HaejoLiveScroll.IO(
        recheck: recheck,
        halted: { guardrail.standing(epoch: request.epoch) },
        write: { position in
            guard let bar = freshBar, bar == N.bar else { return .actionUnsupported }
            written = bar
            scene.writes.append(position)
            switch scene.writeMode {
            case "fail": return .cannotComplete
            case "stuck": break
            case "drift": scene.position = min(max(position + 30, 0), 1000)
            case "moved": scene.position = 700            // the person moved it right after the write
            case "disable": scene.position = position; scene.barEnabled = false   // the content now fits
            default: scene.position = position
            }
            holdPoint("write")
            return .success
        },
        read: {
            // As HaejoLiveScrollAX.readBack: parent, value and AXEnabled in one read, judged by the real rule.
            guard let bar = written else { return nil }
            var parentIsArea = false
            if case .parent(let up) = scene.parent(bar) { parentIsArea = up == areaNode }
            let value: CFTypeRef? = scene.readFails ? nil : NSNumber(value: Double(scene.position) / 1000)
            let back = HaejoLiveScroll.readBackPosition(parentIsArea: parentIsArea, value: value,
                                                        enabled: scene.barEnabled)
            scene.readbacks.append(back ?? -1)
            return back
        })
    // The ordinary act's session adds its timing key; the serve loop's wireReply takes it off.
    var reply = HaejoLiveScroll.perform(action, from: seen.position, epoch: request.epoch, obsID: obsID, io: io)
    reply[HaejoLiveScroll.coordinationKey] = 3
    return reply
}

// MARK: - serve (mirrors HaejoHelper)

func respond(_ raw: [String: Any]) -> [String: Any] {
    var msg = raw
    let kind = msg["type"] as? String ?? ""
    var record: [String: Any] = ["type": kind, "keys": raw.keys.sorted(), "live_epoch": tag(raw["live_epoch"]),
                                 "live_pid": tag(raw["live_pid"]), "live_binding": tag(raw["live_binding"]),
                                 "live_scroll": tag(raw["live_scroll"])]
    if let epoch = raw["live_epoch"] as? String { record["epoch"] = epoch }
    if let pid = HaejoLive.wholeNumber(raw["live_pid"]) { record["pid"] = pid }
    if let binding = raw["live_binding"] as? String { record["binding"] = binding }
    if let action = raw["action"] as? [String: Any] { record["action"] = action }
    if let obs = raw["obs_id"] as? String { record["obs_id"] = obs }
    let reply: [String: Any]
    switch connection.admit(&msg) {
    case .refused(let code):
        reply = HaejoLive.refusal(code)
    case .ordinary:
        switch kind {
        case "ping": reply = pong()
        case "release_targets":
            latestObsID = nil
            reply = ["type": "targets_released", "observation_invalidated": true]
        default: reply = HaejoLive.refusal("wire_ordinary_unexpected")
        }
    case .live(let request):
        let context = HaejoLiveContext(connection, request)
        msg[HaejoLiveContext.key] = context
        let (route, routed) = HaejoLiveContext.route(msg, inFlight: context)
        record["admitted_scroll"] = request.scroll
        if route != .live || routed == nil {
            reply = HaejoLive.refusal("live_context_invalid")
        } else if kind == "observe" {
            reply = liveObserve(msg, request)
        } else if case .scrollVertical? = request.action {
            // As the serve loop: the exact reply loses only the session's timing key.
            reply = HaejoLiveScroll.wireReply(liveScrollAct(msg, request), request: request)
        } else {
            // An R2 act never reaches this helper in these tests: the launcher
            // refuses it first. Counted, never performed.
            scene.ordinaryActs += 1
            reply = HaejoLive.refusal("wire_r2_act_unexpected")
        }
    }
    if reply["type"] as? String == "error", let code = reply["error"] as? String { scene.refusals.append(code) }
    if kind == "act", let live = reply["live"] as? [String: Any], let outcome = live["outcome"] as? String {
        scene.outcomes.append(outcome)
    }
    record["reply"] = reply["type"] as? String ?? ""
    scene.frames.append(record)
    scene.replies.append(reply)
    scene.snapshotHeld = connection.snapshot != nil
    return reply
}

Thread {
    let input = FileHandle(fileDescriptor: socketFD, closeOnDealloc: false)
    var buffer = Data()
    while true {
        let chunk = input.availableData
        if chunk.isEmpty { break }
        buffer.append(chunk)
        while let newline = buffer.firstIndex(of: 0x0A) {
            let line = buffer[buffer.startIndex..<newline]
            buffer = Data(buffer[buffer.index(after: newline)...])
            guard let msg = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else { continue }
            scene.lock.lock()
            scene.raw.append(String(decoding: line, as: UTF8.self))
            let reply = respond(msg)
            scene.lock.unlock()
            guard var data = try? JSONSerialization.data(withJSONObject: reply) else { continue }
            data.append(0x0A)
            data.withUnsafeBytes { raw in
                var sent = 0
                while sent < data.count {
                    let n = write(socketFD, raw.baseAddress!.advanced(by: sent), data.count - sent)
                    if n <= 0 { if errno == EINTR { continue }; return }
                    sent += n
                }
            }
        }
    }
    connection.invalidate()
    close(socketFD)
}.start()

// MARK: - Test control

while let line = readLine() {
    guard let command = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any],
          let op = command["op"] as? String else { emit(["error": "bad_command"]); continue }
    let timeout = min(command["timeout"] as? Double ?? 30, 60)
    switch op {
    case "hold":
        holdLock.lock(); holdAt = command["at"] as? String ?? "recheck"; holdLock.unlock()
        emit(["ok": true]); continue
    case "wait_held":
        emit(["held": holdReached.wait(timeout: .now() + timeout) == .success]); continue
    case "release":
        holdRelease.signal()
        emit(["ok": true]); continue
    case "stop":
        // The helper's own stop flag: read by the guard without scene.lock.
        stopLock.lock(); stopFlag = true; stopLock.unlock()
        emit(["ok": true]); continue
    case "wait_peer_gone":
        let start = ProcessInfo.processInfo.systemUptime, end = start + timeout
        var gone = peerGone()
        while !gone, ProcessInfo.processInfo.systemUptime < end {
            var channel = pollfd(fd: socketFD, events: Int16(POLLIN), revents: 0)
            _ = poll(&channel, 1, Int32(max(1, (end - ProcessInfo.processInfo.systemUptime) * 1000)))
            gone = peerGone()
        }
        emit(["gone": gone]); continue
    default:
        break
    }
    scene.lock.lock()
    switch op {
    case "set":
        scene.apply(command)
        emit(["ok": true])
    case "arm":
        scene.armed = command
        emit(["ok": true])
    case "arm_after_guard":
        scene.armedAfterGuard = command
        emit(["ok": true])
    case "corrupt":
        scene.corrupt = command["kind"] as? String
        emit(["ok": true])
    case "state":
        emit(["frames": scene.frames, "refusals": scene.refusals, "writes": scene.writes, "outcomes": scene.outcomes,
              "raw": scene.raw, "replies": scene.replies, "scroll_observations": scene.scrollObservations,
              "position": scene.position, "ordinary_acts": scene.ordinaryActs, "food": scene.foodValue,
              "projections": scene.projections, "rechecks": scene.rechecks, "snapshot_held": scene.snapshotHeld,
              "readbacks": scene.readbacks, "max_children": HaejoLiveScroll.maxChildren])
    default:
        emit(["error": "unknown_op"])
    }
    scene.lock.unlock()
}
