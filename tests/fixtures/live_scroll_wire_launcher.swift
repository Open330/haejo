// Test-only driver for tests/test_live_scroll_wire.py: the menu app's wire and
// the launcher's live section, joined, for Live vertical scroll.
//
// Compiled with the REAL setup/LiveChannel.swift (epoch, argv, frame encoder,
// reply parser) and the launcher's OWN source sections (vetted(), JSON-line
// I/O, the whole HaejoLive live section). Nothing is signed and no app is
// launched; only admitOrExit's parent/signature check is not taken here.
//
// modes (JSON lines on stdin/stdout):
//   gate <bundle> <pid> <window>
//       {"frame": {...}} -> {"forward": {...}} | {"refuse": code}
//       {"reply_to": type, "reply": {...}} -> {"holds": Gate.accept(...)}
//       {"caps": true} -> {"launcher_capabilities": [...]}
//       {"parse": "<line>"} -> the menu's LiveChannelWire.parseReply alone: {"parsed": summary} | {"fault"}
//       {"menu": "partial"|"final", "text"} | {"menu": "confirm", "token"} -> consent as run() feeds it
//       {"python": {reply} | "<line>"} -> pythonReply + replyAllowed as run() checks; a confirm card is noted
//   menu <python> <home> <helper fd> <helper pid> <bundle> <pid> <window>
//       runs HaejoLive.run with private pipes; the test speaks as the menu:
//       {"op":"send","type","text"} | {"op":"confirm"[,"token"]} | {"op":"read"} | {"op":"close"}

import CoreGraphics
import Darwin
import Foundation

func emit(_ value: Any) {
    var data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    data.append(0x0A)
    FileHandle.standardOutput.write(data)
}

func command() -> [String: Any]? {
    while let line = readLine() {
        if let object = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any] { return object }
        emit(["error": "bad_command"])
    }
    return nil
}

let wireArgs = CommandLine.arguments
let wireMode = wireArgs[1]

func directive(bundle: String, pid: String, window: String) -> (HaejoLive.Directive, [String])? {
    guard let epoch = LiveChannelWire.newEpoch(), let pid = Int32(pid), let window = UInt32(window),
          let argv = LiveChannelWire.arguments(bundle: bundle, pid: pid, windowID: window, epoch: epoch),
          case .live(let directive) = HaejoLive.classify(["haejo"] + argv) else { return nil }
    return (directive, argv)
}

/// Everything the menu's parser kept of one reply, by name.
func summary(_ reply: LiveReply) -> [String: Any] {
    var out: [String: Any] = ["state": reply.state, "reason": reply.reason, "has_token": reply.token != nil]
    if let kind = reply.kind { out["kind"] = kind }
    if let label = reply.label { out["label"] = label }
    if let amount = reply.amount { out["amount"] = amount }
    if let previous = reply.previous { out["previous"] = previous }
    if let row = reply.row { out["row"] = row }
    if let number = reply.number { out["number"] = number }
    if let reference = reply.reference { out["reference"] = reference }
    if let direction = reply.direction { out["direction"] = direction }
    if let from = reply.scrollFrom { out["scroll_from"] = from }
    if let to = reply.scrollTo { out["scroll_to"] = to }
    // Read-only survey (tests/test_live_survey_wire.py): what the menu kept.
    if let counts = reply.surveyCounts { out["counts"] = counts }
    if let ordered = reply.surveyOrdered { out["ordered"] = ordered }
    if let kind = reply.markKind { out["mark_kind"] = kind }
    if let marks = reply.marks { out["marks"] = marks }
    func rect(_ r: CGRect) -> [Double] { [r.origin.x, r.origin.y, r.size.width, r.size.height].map { Double($0) } }
    if let frame = reply.targetFrame { out["target_frame"] = rect(frame) }
    if let frame = reply.windowFrame { out["window_frame"] = rect(frame) }
    return out
}

if wireMode == "gate" {
    guard let admitted = directive(bundle: wireArgs[2], pid: wireArgs[3], window: wireArgs[4]) else {
        emit(["error": "directive_refused"]); exit(2)
    }
    let (live, argv) = admitted
    emit(["epoch": live.epoch, "argv": argv])
    let consent = HaejoLive.Consent()
    let gate = HaejoLive.Gate(live, consent: consent)
    while let cmd = command() {
        if let type = cmd["menu"] as? String {
            let encoded = type == "confirm"
                ? LiveChannelWire.confirmFrame(epoch: live.epoch, token: cmd["token"] as? String ?? "")
                : LiveChannelWire.textFrame(epoch: live.epoch, type: type, text: cmd["text"] as? String ?? "")
            guard let encoded, let frame = HaejoLive.menuRequest(Data(encoded.dropLast()), epoch: live.epoch) else {
                emit(["menu_refused": true]); continue
            }
            switch frame["type"] as? String {
            case "partial"?, "final"?:
                consent.noteSpeech(frame["type"] as? String ?? ""); emit(["forwarded": true])
            case "confirm"?:
                let token = frame["token"] as? String ?? ""
                let valid = consent.checkConfirm(token)
                if valid { consent.approve(token) }
                emit(["forwarded": true, "valid": valid])
            default: emit(["forwarded": true])
            }
            continue
        }
        if cmd["python"] != nil {
            // A dict, re-encoded, or (survey shape checks) the exact line Python would write.
            guard let line = (cmd["python"] as? String).map({ Data($0.utf8) })
                    ?? (cmd["python"] as? [String: Any]).flatMap({ try? JSONSerialization.data(withJSONObject: $0) })
            else { emit(["error": "bad_command"]); continue }
            guard let frame = HaejoLive.pythonReply(line, epoch: live.epoch), consent.replyAllowed(frame) else {
                emit(["python_refused": true]); continue
            }
            if frame["state"] as? String == "confirm" { consent.noteCard(frame) }
            emit(["forwarded": true, "withheld": consent.isWithheld])
            continue
        }
        if let text = cmd["parse"] as? String {
            // The menu's own parser alone, on one exact Python line (survey shape checks).
            let line = Data(text.utf8)
            switch LiveChannelWire.parseReply(line, epoch: live.epoch) {
            case .success(let parsed): emit(["parsed": summary(parsed)])
            case .failure(let fault): emit(["fault": fault.rawValue])
            }
        } else if cmd["caps"] != nil {
            emit(["launcher_capabilities": gate.launcherCapabilities])
        } else if let frame = cmd["frame"] as? [String: Any] {
            switch gate.admit(frame) {
            case .forward(let out): emit(["forward": out])
            case .refuse(let code): emit(["refuse": code])
            }
        } else if let type = cmd["reply_to"] as? String, let reply = cmd["reply"] as? [String: Any] {
            emit(["holds": gate.accept(to: type, reply)])
        } else {
            emit(["error": "bad_command"])
        }
    }
    exit(0)
}

// MARK: - menu mode

guard wireMode == "menu", wireArgs.count == 9, let helperFD = Int32(wireArgs[4]), let helperPID = Int(wireArgs[5]),
      let admitted = directive(bundle: wireArgs[6], pid: wireArgs[7], window: wireArgs[8]) else {
    emit(["error": "directive_refused"]); exit(2)
}
let (live, argv) = admitted
var toLauncher: [Int32] = [0, 0], fromLauncher: [Int32] = [0, 0]
guard pipe(&toLauncher) == 0, pipe(&fromLauncher) == 0 else { emit(["error": "pipe"]); exit(2) }
for fd in [toLauncher[1], fromLauncher[0]] { _ = fcntl(fd, F_SETFD, FD_CLOEXEC) }
emit(["epoch": live.epoch, "argv": argv,
      "pipes": HaejoLive.pipesProblem(input: toLauncher[0], output: fromLauncher[1]) ?? "ok"])

let finished = DispatchSemaphore(value: 0)
nonisolated(unsafe) var exitCode: Int32 = -1
nonisolated(unsafe) var connected = false
let environment = HaejoLive.environment(["HOME": wireArgs[3], "LANG": "en_US.UTF-8", "BW_SESSION": "must-not-cross"])
Thread {
    exitCode = HaejoLive.run(live, python: wireArgs[2], environment: environment,
                             connect: { if connected { return nil }; connected = true; return helperFD },
                             helperPeer: { _ in ["pid": helperPID, "pid_version": 1] },
                             menuIn: toLauncher[0], menuOut: fromLauncher[1])
    close(fromLauncher[1])
    finished.signal()
}.start()

var inbox = Data()
var lastToken: String? = nil

/// One reply line from the launcher, parsed by the menu's own parser. The raw
/// key set rides along so the test can hold the exact wire shape.
func readReply(timeout: Double) -> [String: Any] {
    let deadline = Date().addingTimeInterval(timeout)
    while true {
        if let newline = inbox.firstIndex(of: 0x0A) {
            let line = Data(inbox[inbox.startIndex..<newline])
            inbox = Data(inbox[inbox.index(after: newline)...])
            let keys = ((try? JSONSerialization.jsonObject(with: line)) as? [String: Any]).map { $0.keys.sorted() } ?? []
            switch LiveChannelWire.parseReply(line, epoch: live.epoch) {
            case .success(let reply):
                if reply.state == "confirm" { lastToken = reply.token }
                var out = summary(reply)
                out["wire_keys"] = keys
                return out
            case .failure(let fault):
                return ["fault": fault.rawValue, "wire_keys": keys]
            }
        }
        let remaining = deadline.timeIntervalSinceNow
        if remaining <= 0 { return ["timeout": true] }
        var poller = pollfd(fd: fromLauncher[0], events: Int16(POLLIN), revents: 0)
        if poll(&poller, 1, Int32(min(remaining, 1) * 1000)) <= 0 { continue }
        var chunk = [UInt8](repeating: 0, count: 16384)
        let count = read(fromLauncher[0], &chunk, chunk.count)
        if count <= 0 { return ["eof": true] }
        inbox.append(contentsOf: chunk[0..<count])
    }
}

func send(_ frame: Data?) -> [String: Any] {
    guard let frame else { return ["sent": false] }
    let written = frame.withUnsafeBytes { write(toLauncher[1], $0.baseAddress!, frame.count) }
    return ["sent": written == frame.count]
}

while let cmd = command() {
    switch cmd["op"] as? String ?? "" {
    case "send":
        emit(send(LiveChannelWire.textFrame(epoch: live.epoch, type: cmd["type"] as? String ?? "",
                                            text: cmd["text"] as? String ?? "")))
    case "confirm":
        emit(send(LiveChannelWire.confirmFrame(epoch: live.epoch, token: cmd["token"] as? String ?? lastToken ?? "")))
    case "read":
        emit(readReply(timeout: cmd["timeout"] as? Double ?? 20))
    case "close":
        close(toLauncher[1])
        let waited = finished.wait(timeout: .now() + 30) == .success
        var rest: [[String: Any]] = []
        while waited {
            let reply = readReply(timeout: 2)
            if reply["eof"] != nil || reply["timeout"] != nil { break }
            rest.append(reply)
        }
        emit(["exit": waited ? Int(exitCode) : -1, "rest": rest])
        exit(0)
    default:
        emit(["error": "unknown_op"])
    }
}
