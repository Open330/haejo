// Test-only helper end for tests/test_live_wire.py.
//
// Compiled together with the REAL helper/LiveDirective.swift and the helper's
// own `helperCapabilities` literal (extracted from HaejoHelper.swift). It serves
// one L2 connection on an inherited socket the way HaejoHelper's `serve`,
// `liveObserve` and `liveAct` glue does: every frame goes through
// HaejoLiveConnection.admit, observations are built by HaejoLiveSnapshotBuilder
// from synthetic element facts (Korean labels, no AX), and the one input goes
// through HaejoLiveGuard + HaejoLiveDispatch into an in-memory scene. No AX
// tree, app, screen, input or network is touched.
//
// argv: <socket fd> <bundle> <pid> <window id>
// stdin/stdout: JSON-line control from the test (set, arm, state, kinds, quit).

import ApplicationServices
import CoreGraphics
import Foundation

// A reply written after the launcher hung up must not kill this process.
signal(SIGPIPE, SIG_IGN)
let argv = CommandLine.arguments
let socketFD = Int32(argv[1])!
let bundle = argv[2]
let targetPID = Int32(argv[3])!
let windowID = UInt32(argv[4])!
let windowFrame = CGRect(x: 100, y: 80, width: 800, height: 600)
let processStart = 1234.5
// The expense fixture's page, as Safari's top-level AXWebArea reports it.
let fixturePage = "http://127.0.0.1:8765/expense"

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

final class Scene: @unchecked Sendable {
    let lock = NSLock()
    let rows: [(key: String, label: String)] = [("transport", "교통비 금액"), ("food", "식비 금액"), ("books", "도서비 금액")]
    var values: [String: String] = ["transport": "", "food": "18000", "books": ""]
    var armed: (key: String, value: String)? = nil
    var frames: [[String: Any]] = []
    var raw: [String] = []
    var refusals: [String] = []
    var writes: [[String]] = []
    var presses: [String] = []
    var outcomes: [String] = []
    var observations: [[String: Any]] = []
    var snapshotHeld = false

    /// Every element of the pinned window, by observation index.
    func elements() -> [(index: Int, facts: HaejoLiveFacts, key: String?)] {
        var out: [(HaejoLiveFacts, String?)] = []
        func button(_ title: String, _ id: String, _ x: Double, _ y: Double, key: String? = nil) {
            var f = HaejoLiveFacts(); f.role = "AXButton"; f.title = title; f.identifier = id
            f.frame = CGRect(x: x, y: y, width: x > 500 ? 80 : 32, height: x > 500 ? 28 : 24)
            f.enabled = true; f.pressable = true
            out.append((f, key))
        }
        button("굵게", "format-bold", 120, 100)
        button("기울임", "format-italic", 160, 100)
        var secret = HaejoLiveFacts(); secret.role = "AXTextField"; secret.subrole = "AXSecureTextField"
        secret.description = "비밀번호 금액"; secret.identifier = "pw"; secret.value = "1234"
        secret.frame = CGRect(x: 120, y: 140, width: 160, height: 24); secret.enabled = true; secret.valueSettable = true
        out.append((secret, nil))
        for (position, row) in rows.enumerated() {
            let y = 180.0 + 50.0 * Double(position + 1)
            var field = HaejoLiveFacts(); field.role = "AXTextField"; field.description = row.label
            field.identifier = "haejo-live-\(row.key)-amount"; field.frame = CGRect(x: 400, y: y, width: 160, height: 28)
            field.enabled = true; field.valueSettable = true; field.value = values[row.key]
            out.append((onPage(field), row.key))
            button("제출", "haejo-live-\(row.key)-submit", 580, y, key: row.key)
            out[out.count - 1].0 = onPage(out[out.count - 1].0)
            var status = HaejoLiveFacts(); status.role = "AXStaticText"; status.description = "대기 중"
            status.identifier = "haejo-live-\(row.key)-status"; status.frame = CGRect(x: 400, y: y + 30, width: 260, height: 16)
            out.append((status, nil))
        }
        return out.enumerated().map { (index: $0.offset, facts: $0.element.0, key: $0.element.1) }
    }

    func onPage(_ facts: HaejoLiveFacts) -> HaejoLiveFacts {
        var f = facts; f.web = true; f.webTopLevel = true; f.webArea = 77; f.page = fixturePage
        return f
    }

    /// The pinned window, on screen, its app in front.
    func scope(_ bundleID: String = bundle) -> HaejoLiveScope {
        HaejoLiveScope(bundle: bundleID, pid: targetPID, start: processStart, windowID: windowID, windowFrame: windowFrame,
                       frontPID: targetPID, onScreen: true, windowFront: true)
    }

    func snapshot(epoch: String, obsID: String, bundleID: String = bundle) -> HaejoLiveSnapshot {
        HaejoLiveSnapshotBuilder.build(epoch: epoch, obsID: obsID, scope: scope(bundleID),
                                       elements: elements().map { (index: $0.index, facts: $0.facts) }, complete: true)
    }
}

let scene = Scene()

// MARK: - The helper connection (mirrors HaejoHelper serve/liveObserve/liveAct)

let connection = HaejoLiveConnection(epochs: HaejoLiveEpochs())
var latestObsID: String? = nil
var observationCount = 0

func pong() -> [String: Any] {
    ["type": "pong", "trusted": true, "capabilities": helperCapabilities,
     "helper_process": ["pid": Int(getpid()), "start_time": 1000.25]]
}

func liveObserve(_ msg: [String: Any], _ request: HaejoLiveRequest) -> [String: Any] {
    connection.snapshot = nil
    guard msg["target"] as? String == bundle, HaejoLive.wholeNumber(msg["window_scope_id"]) == Int(windowID),
          request.pid == targetPID, request.target == bundle,
          connection.windowID == Int(windowID) else { return HaejoLive.refusal("live_scope_unavailable") }
    guard connection.pin(start: processStart) else {
        connection.invalidate()
        return HaejoLive.refusal("live_scope_changed")
    }
    observationCount += 1
    let obsID = "wire-obs-\(observationCount)"
    latestObsID = obsID
    let snapshot = scene.snapshot(epoch: request.epoch, obsID: obsID)
    connection.snapshot = snapshot
    scene.observations.append(["obs_id": obsID, "bindings": Dictionary(uniqueKeysWithValues:
        snapshot.items.filter { !$0.binding.isEmpty }.map { ($0.facts.identifier, $0.binding) })])
    // As the helper: the whole reply is type, obs_id, target and the live block.
    return snapshot.reply(target: bundle)
}

/// As the helper's per-request `disconnected()` (ParallelWindows.swift): a
/// hang-up or error on the connection, or a zero-byte peek (orderly EOF).
func peerGone() -> Bool {
    var channel = pollfd(fd: socketFD, events: 0, revents: 0)
    _ = poll(&channel, 1, 0)
    if channel.revents & Int16(POLLHUP | POLLERR | POLLNVAL) != 0 { return true }
    var byte: UInt8 = 0
    return recv(socketFD, &byte, 1, MSG_PEEK | MSG_DONTWAIT) == 0
}

// Test-only pause at the guard's last element read before the one input,
// driven over the control pipe (hold / wait_held / release). No timing.
let holdLock = NSLock()
nonisolated(unsafe) var holdArmed = false
let holdReached = DispatchSemaphore(value: 0)
let holdRelease = DispatchSemaphore(value: 0)

func liveAct(_ msg: [String: Any], _ request: HaejoLiveRequest) -> [String: Any] {
    guard let action = request.action, let binding = request.binding, let obsID = msg["obs_id"] as? String,
          msg["target"] as? String == bundle, HaejoLive.wholeNumber(msg["window_scope_id"]) == Int(windowID) else {
        return HaejoLive.refusal("live_action_not_allowed")
    }
    func refused(_ code: String) -> [String: Any] {
        HaejoLiveDispatch.reply(action, epoch: request.epoch, obsID: obsID, outcome: "not_started", error: code)
    }
    let held = connection.snapshot
    defer { connection.snapshot = nil; latestObsID = nil }
    guard let snapshot = held, snapshot.epoch == request.epoch, snapshot.obsID == obsID, obsID == latestObsID else {
        return refused("live_observation_stale")
    }
    guard snapshot.complete else { return refused("live_observation_incomplete") }
    guard let item = snapshot.item(action.index), item.kind == action.kind, item.binding == binding else {
        return refused("live_binding_mismatch")
    }
    if let raw = msg["click_deadline_uptime"] {
        guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              number.doubleValue.isFinite, number.doubleValue > 0 else { return refused("invalid_click_deadline") }
    }
    // The UI may change between the approval's observation and the input.
    if let change = scene.armed { scene.values[change.key] = change.value; scene.armed = nil }
    let key = scene.elements()[item.index].key ?? ""
    let guardrail = HaejoLiveGuard(
        stopped: { false }, callerGone: { peerGone() }, expired: { connection.expired },
        currentEpoch: { connection.currentEpoch },
        observationCurrent: { latestObsID == obsID },
        scopeCurrent: { connection.windowID == Int(windowID) && connection.processStart == processStart },
        foreground: { snapshot.scope.foreground },
        freshBinding: {
            holdLock.lock(); let hold = holdArmed; holdArmed = false; holdLock.unlock()
            if hold { holdReached.signal(); holdRelease.wait() }
            let now = scene.elements()
            guard now.indices.contains(item.index) else { return nil }
            if let paired = item.pairedIndex {
                return HaejoLiveBinding.submit(epoch: request.epoch, scope: snapshot.scope, index: item.index,
                                               facts: now[item.index].facts, pairedIndex: paired, paired: now[paired].facts)
            }
            return HaejoLiveBinding.amount(epoch: request.epoch, scope: snapshot.scope, index: item.index,
                                           facts: now[item.index].facts)
        })
    let io = HaejoLiveIO(
        recheck: { guardrail.problem(epoch: request.epoch, binding: binding) },
        write: { value in scene.values[key] = value; scene.writes.append([key, value]); return .success },
        read: { scene.values[key] },
        press: { scene.presses.append(key); return .success },
        settle: { _, done in done() })
    return HaejoLiveDispatch.perform(action, epoch: request.epoch, obsID: obsID, io: io)
}

func respond(_ raw: [String: Any]) -> [String: Any] {
    var msg = raw
    let kind = msg["type"] as? String ?? ""
    var record: [String: Any] = ["type": kind, "keys": raw.keys.sorted(), "live_epoch": tag(raw["live_epoch"]),
                                 "live_pid": tag(raw["live_pid"]), "live_binding": tag(raw["live_binding"])]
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
        reply = kind == "observe" ? liveObserve(msg, request) : liveAct(msg, request)
    }
    if reply["type"] as? String == "error", let code = reply["error"] as? String { scene.refusals.append(code) }
    if let live = reply["live"] as? [String: Any], let outcome = live["outcome"] as? String, kind == "act" {
        scene.outcomes.append(outcome)
    }
    record["reply"] = reply["type"] as? String ?? ""
    scene.frames.append(record)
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
    // Hold controls never take scene.lock: the serve thread holds it while paused.
    let timeout = command["timeout"] as? Double ?? 30
    switch op {
    case "hold":
        holdLock.lock(); holdArmed = true; holdLock.unlock()
        emit(["ok": true]); continue
    case "wait_held":
        emit(["held": holdReached.wait(timeout: .now() + timeout) == .success]); continue
    case "release":
        holdRelease.signal()
        emit(["ok": true]); continue
    case "wait_peer_gone":
        // Block on the socket itself (no sleep) until the peer's EOF/hang-up shows.
        let start = ProcessInfo.processInfo.systemUptime, end = start + timeout
        var gone = peerGone()
        while !gone, ProcessInfo.processInfo.systemUptime < end {
            var channel = pollfd(fd: socketFD, events: Int16(POLLIN), revents: 0)
            _ = poll(&channel, 1, Int32(max(1, (end - ProcessInfo.processInfo.systemUptime) * 1000)))
            gone = peerGone()
        }
        emit(["gone": gone, "waited_ms": Int((ProcessInfo.processInfo.systemUptime - start) * 1000)]); continue
    default:
        break
    }
    scene.lock.lock()
    switch op {
    case "set":
        scene.values[command["key"] as! String] = (command["value"] as! String)
        emit(["ok": true])
    case "arm":
        scene.armed = (command["key"] as! String, command["value"] as! String)
        emit(["ok": true])
    case "elements":
        emit(["elements": scene.elements().map { ["index": $0.index, "identifier": $0.facts.identifier,
                                                   "frame": HaejoLiveSnapshot.rect($0.facts.frame ?? .zero)] }])
    case "kinds":
        let snap = scene.snapshot(epoch: String(repeating: "e", count: 32), obsID: "k", bundleID: command["bundle"] as! String)
        emit(["kinds": snap.items.compactMap { item in item.kind.map { "\(item.facts.identifier):\($0.rawValue)" } }])
    case "state":
        emit(["frames": scene.frames, "refusals": scene.refusals, "writes": scene.writes, "presses": scene.presses,
              "outcomes": scene.outcomes, "raw": scene.raw, "observations": scene.observations, "values": scene.values,
              "snapshot_held": scene.snapshotHeld])
    default:
        emit(["error": "unknown_op"])
    }
    scene.lock.unlock()
}
