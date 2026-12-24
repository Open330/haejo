// Test-only helper end for tests/test_live_survey_wire.py (read-only screen survey).
//
// Compiled with the REAL helper/LiveDirective.swift and the helper's own
// `helperCapabilities` literal. Every frame goes through the real
// HaejoLiveConnection.admit and HaejoLiveContext.route; every live observe is
// the real HaejoLiveSnapshotBuilder over synthetic element facts the test
// sets (no AX tree, app, screen, pointer, key, microphone or network). The
// survey adds nothing to the helper: an act is never expected and is counted
// and refused here, never performed.
//
// argv: <socket fd> <bundle> <pid> <window id>
// stdin/stdout: JSON-line control: scene, hold, wait_held, release, state.

import CoreGraphics
import Foundation

signal(SIGPIPE, SIG_IGN)
let argv = CommandLine.arguments
let socketFD = Int32(argv[1])!
let bundle = argv[2]
let targetPID = Int32(argv[3])!
let windowID = UInt32(argv[4])!
let windowFrame = CGRect(x: 100, y: 80, width: 800, height: 600)
let processStart = 1234.5

func emit(_ value: Any) {
    var data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    data.append(0x0A)
    FileHandle.standardOutput.write(data)
}

final class Scene: @unchecked Sendable {
    let lock = NSLock()
    var elements: [(index: Int, facts: HaejoLiveFacts)] = []
    var complete = true
    var frames: [[String: Any]] = []
    var acts = 0
    var observations = 0

    func set(_ raw: [[String: Any]], complete: Bool) {
        self.complete = complete
        elements = raw.enumerated().map { offset, e in
            var f = HaejoLiveFacts()
            f.role = e["role"] as? String ?? ""
            f.subrole = e["subrole"] as? String ?? ""
            f.description = e["label"] as? String ?? ""
            f.identifier = e["identifier"] as? String ?? ""
            if let r = e["frame"] as? [Int], r.count == 4 { f.frame = CGRect(x: r[0], y: r[1], width: r[2], height: r[3]) }
            f.enabled = e["enabled"] as? Bool ?? true
            f.pressable = f.role == "AXButton"
            f.valueSettable = ["AXTextField", "AXSearchField", "AXTextArea"].contains(f.role)
            f.value = e["value"] as? String
            return (index: offset, facts: f)
        }
    }
}

let scene = Scene()
let connection = HaejoLiveConnection(epochs: HaejoLiveEpochs())
var observationCount = 0

let holdLock = NSLock()
nonisolated(unsafe) var holdArmed = false
let holdReached = DispatchSemaphore(value: 0)
let holdRelease = DispatchSemaphore(value: 0)

func liveObserve(_ msg: [String: Any], _ request: HaejoLiveRequest) -> [String: Any] {
    connection.snapshot = nil
    guard msg["target"] as? String == bundle, request.pid == targetPID, connection.windowID == Int(windowID) else {
        return HaejoLive.refusal("live_scope_unavailable")
    }
    guard connection.pin(start: processStart) else {
        connection.invalidate()
        return HaejoLive.refusal("live_scope_changed")
    }
    observationCount += 1
    scene.observations += 1
    let scope = HaejoLiveScope(bundle: bundle, pid: targetPID, start: processStart, windowID: windowID,
                               windowFrame: windowFrame, frontPID: targetPID, onScreen: true, windowFront: true)
    let snapshot = HaejoLiveSnapshotBuilder.build(epoch: request.epoch, obsID: "survey-wire-obs-\(observationCount)",
                                                  scope: scope, elements: scene.elements, complete: scene.complete)
    connection.snapshot = snapshot
    return snapshot.reply(target: bundle)
}

func respond(_ raw: [String: Any]) -> [String: Any] {
    var msg = raw
    let kind = msg["type"] as? String ?? ""
    var record: [String: Any] = ["type": kind, "keys": raw.keys.sorted()]
    let reply: [String: Any]
    switch connection.admit(&msg) {
    case .refused(let code):
        reply = HaejoLive.refusal(code)
    case .ordinary:
        switch kind {
        case "ping":
            reply = ["type": "pong", "trusted": true, "capabilities": helperCapabilities,
                     "helper_process": ["pid": Int(getpid()), "start_time": 1000.25]]
        case "release_targets":
            reply = ["type": "targets_released", "observation_invalidated": true]
        default: reply = HaejoLive.refusal("wire_ordinary_unexpected")
        }
    case .live(let request):
        let context = HaejoLiveContext(connection, request)
        msg[HaejoLiveContext.key] = context
        let (route, routed) = HaejoLiveContext.route(msg, inFlight: context)
        if route != .live || routed == nil {
            reply = HaejoLive.refusal("live_context_invalid")
        } else if kind == "observe" {
            reply = liveObserve(msg, request)
        } else {
            scene.acts += 1             // a survey never acts
            reply = HaejoLive.refusal("wire_act_unexpected")
        }
    }
    record["reply"] = reply["type"] as? String ?? ""
    if let code = reply["error"] as? String { record["error"] = code }
    scene.frames.append(record)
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
            if msg["type"] as? String == "observe" {
                holdLock.lock(); let hold = holdArmed; holdArmed = false; holdLock.unlock()
                if hold { holdReached.signal(); _ = holdRelease.wait(timeout: .now() + 60) }
            }
            scene.lock.lock()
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

while let line = readLine() {
    guard let command = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any],
          let op = command["op"] as? String else { emit(["error": "bad_command"]); continue }
    switch op {
    case "hold":
        holdLock.lock(); holdArmed = true; holdLock.unlock()
        emit(["ok": true]); continue
    case "wait_held":
        emit(["held": holdReached.wait(timeout: .now() + min(command["timeout"] as? Double ?? 30, 60)) == .success])
        continue
    case "release":
        holdRelease.signal()
        emit(["ok": true]); continue
    default:
        break
    }
    scene.lock.lock()
    switch op {
    case "scene":
        scene.set(command["elements"] as? [[String: Any]] ?? [], complete: command["complete"] as? Bool ?? true)
        emit(["ok": true])
    case "state":
        emit(["frames": scene.frames, "acts": scene.acts, "observations": scene.observations])
    default:
        emit(["error": "unknown_op"])
    }
    scene.lock.unlock()
}
