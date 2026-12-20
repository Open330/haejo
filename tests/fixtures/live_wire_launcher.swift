// Test-only driver for tests/test_live_wire.py: the menu app's wire and the
// launcher's live section, joined.
//
// Compiled with the REAL setup/LiveChannel.swift (LiveChannelWire: epoch,
// argv, frame encoder, reply parser) and the launcher's OWN source sections
// (vetted(), JSON-line I/O, the whole HaejoLive live section). Nothing is
// signed, no app or helper is launched; admitOrExit's parent/signature check
// is the one production step not taken here (it is covered by
// tests/test_live_launcher.py) — the directive still comes from
// HaejoLive.classify over the menu encoder's exact argv.
//
// modes (JSON lines on stdin/stdout):
//   gate <bundle> <pid> <window>
//       {"frame": {...}} -> {"forward": {...}} | {"refuse": code}
//       {"reply_to": type, "reply": {...}} -> {"holds": Gate.accept(...)}
//       {"menu_text": str, "type": "partial"|"final"} -> encoder/launcher verdicts
//       {"menu": "partial"|"final", "text"} | {"menu": "confirm", "token"} -> consent as run() feeds it
//       {"python": {reply}} -> pythonReply-validated; a confirm card is noted as run() does
//   menu <python> <home> <helper fd> <helper pid> <bundle> <pid> <window>
//       runs HaejoLive.run with private pipes; the test speaks as the menu:
//       {"op":"send","type","text"[,"reference"]} | {"op":"confirm"[,"token"]} | {"op":"read"} | {"op":"close"}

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

/// The menu's own epoch and argv, admitted by the launcher's own classifier.
func directive(bundle: String, pid: String, window: String) -> (HaejoLive.Directive, [String])? {
    guard let epoch = LiveChannelWire.newEpoch(), let pid = Int32(pid), let window = UInt32(window),
          let argv = LiveChannelWire.arguments(bundle: bundle, pid: pid, windowID: window, epoch: epoch),
          case .live(let directive) = HaejoLive.classify(["haejo"] + argv) else { return nil }
    return (directive, argv)
}

func summary(_ reply: LiveReply) -> [String: Any] {
    var out: [String: Any] = ["state": reply.state, "reason": reply.reason, "has_token": reply.token != nil]
    if let kind = reply.kind { out["kind"] = kind }
    if let label = reply.label { out["label"] = label }
    if let amount = reply.amount { out["amount"] = amount }
    if let previous = reply.previous { out["previous"] = previous }
    if let row = reply.row { out["row"] = row }
    if let number = reply.number { out["number"] = number }
    if let reference = reply.reference { out["reference"] = reference }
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
    // One fresh consent per directive, fed exactly as HaejoLive.run's relays do:
    // only frames the launcher's own validators accept, menu frames encoded by
    // the menu's own LiveChannelWire, the confirm "forwarded" before approve.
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
            case "final"?: consent.noteFinal(); emit(["forwarded": true])
            case "confirm"?:
                let token = frame["token"] as? String ?? ""
                let valid = consent.checkConfirm(token)
                if valid { consent.approve(token) }        // the write to Python succeeded
                emit(["forwarded": true, "valid": valid])
            default: emit(["forwarded": true])
            }
            continue
        }
        if let reply = cmd["python"] as? [String: Any] {
            let line = try! JSONSerialization.data(withJSONObject: reply)
            guard let frame = HaejoLive.pythonReply(line, epoch: live.epoch) else { emit(["python_refused": true]); continue }
            if frame["state"] as? String == "confirm" { consent.noteCard(frame) }
            emit(["forwarded": true, "withheld": consent.isWithheld])
            continue
        }
        if let frame = cmd["frame"] as? [String: Any] {
            switch gate.admit(frame) {
            case .forward(let out): emit(["forward": out])
            case .refuse(let code): emit(["refuse": code])
            }
        } else if let type = cmd["reply_to"] as? String, let reply = cmd["reply"] as? [String: Any] {
            emit(["holds": gate.accept(to: type, reply)])
        } else if let text = cmd["menu_text"] as? String, let type = cmd["type"] as? String {
            guard let frame = LiveChannelWire.textFrame(epoch: live.epoch, type: type, text: text) else {
                emit(["encoded": false]); continue
            }
            let line = frame.dropLast()
            emit(["encoded": true, "bytes": line.count, "line": String(decoding: line, as: UTF8.self),
                  "launcher": HaejoLive.menuRequest(Data(line), epoch: live.epoch) != nil])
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

/// One reply line from the launcher, parsed by the menu's own parser.
func readReply(timeout: Double) -> [String: Any] {
    let deadline = Date().addingTimeInterval(timeout)
    while true {
        if let newline = inbox.firstIndex(of: 0x0A) {
            let line = Data(inbox[inbox.startIndex..<newline])
            inbox = Data(inbox[inbox.index(after: newline)...])
            switch LiveChannelWire.parseReply(line, epoch: live.epoch) {
            case .success(let reply):
                if reply.state == "confirm" { lastToken = reply.token }
                return summary(reply)
            case .failure(let fault):
                return ["fault": fault.rawValue]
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
                                            text: cmd["text"] as? String ?? "", reference: cmd["reference"] as? String)))
    case "confirm":
        emit(send(LiveChannelWire.confirmFrame(epoch: live.epoch, token: cmd["token"] as? String ?? lastToken ?? "")))
    case "read":
        emit(readReply(timeout: cmd["timeout"] as? Double ?? 20))
    case "close":
        // As the app does at the end of a directive: close input, then collect.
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
