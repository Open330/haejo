import CoreGraphics
import Darwin
import Dispatch
import Foundation
import Security

// Haejo Live: the menu app's private channel to one signed launcher process.
//
// One directive = one `begin`: a fresh random epoch, one exact launcher
// process (`launcher/haejo live <bundle> <pid> <windowID> <epoch>`), and the
// two pipes the app holds for that process alone. No socket, no shell, no
// user text on argv, nothing logged. Every reply passes a strict parser bound
// to the current epoch; anything malformed, stale, oversize or late ends the
// directive and terminates that exact child. A child is signalled only while
// it is still unreaped, so its pid cannot belong to an unrelated process.

/// One validated reply from the live runtime, for local ephemeral display only.
struct LiveReply: Equatable, Sendable {
    let state: String
    let reason: String
    let kind: String?
    let token: String?
    let label: String?
    let amount: Int?
    let previous: Int?
    let row: Int?
    let windowFrame: CGRect?
    let targetFrame: CGRect?
    let number: Int?
    /// Opaque one-use digest of a located item (state "located", kind "locate"
    /// only). Display-only hint for the next directive; never an approval.
    var reference: String? = nil
    /// Vertical scroll card and verified frame only (kind "scroll"): the
    /// direction code and integer thousandths 0...1000. Display-only; the
    /// channel never derives or sends anything from them.
    var direction: String? = nil
    var scrollFrom: Int? = nil
    var scrollTo: Int? = nil
    /// Read-only screen survey only (state "surveyed", kind "survey"): the
    /// seven role counts, the roles whose ordinals are safe to name (fixed
    /// order), and for a marked survey the one role and its numbered rects
    /// `[n, x, y, w, h]`. Display-only; never an approval or a target.
    var surveyCounts: [String: Int]? = nil
    var surveyOrdered: [String]? = nil
    var markKind: String? = nil
    var marks: [[Int]]? = nil

    static func failure(_ fault: LiveChannelFault) -> LiveReply {
        LiveReply(state: "error", reason: fault.rawValue, kind: nil, token: nil, label: nil, amount: nil,
                  previous: nil, row: nil, windowFrame: nil, targetFrame: nil, number: nil)
    }
}

/// Reasons the channel itself reports, always with state "error".
enum LiveChannelFault: String, Error, Sendable {
    case invalidTarget = "invalid_target"            // bundle/pid/window refused before launch
    case epochUnavailable = "epoch_unavailable"      // no secure random bytes
    case signingUnavailable = "signing_unavailable"  // this app has no valid team signature
    case launcherUntrusted = "launcher_untrusted"    // launcher missing, moved or not our signed launcher
    case launchFailed = "launch_failed"              // pipes or posix_spawn failed
    case inputTooLong = "input_too_long"             // final text exceeded the frame bound
    case secondFinal = "second_final"                // a second final in one directive
    case malformedReply = "malformed_reply"          // not one strict reply object
    case staleReply = "stale_reply"                  // reply carried another epoch
    case unexpectedReply = "unexpected_reply"        // valid shape, wrong moment (e.g. card before final)
    case replyTooLarge = "reply_too_large"
    case tooManyReplies = "too_many_replies"
    case channelClosed = "channel_closed"            // EOF or write failure before a result
    case expired = "expired"                         // no final, or card not pressed, in time
    case timeout = "timeout"                         // no result after final/confirm in time
}

/// Deadlines. Production uses `.standard`; tests shorten them.
///
/// The channel starts before speech does, so `entry` must outlast LiveSpeech's
/// 60 s recording cap plus its <=8 s finalization: a 30 s entry cancelled a
/// directive at half the recording limit. `total` covers entry + result +
/// card + result (70+30+30+30) with slack and stays below the Python/helper
/// (170 s) and launcher (180 s) safety caps, so the menu always ends first.
/// Result and card deadlines stay 30 s and are never extended or renewed.
struct LiveChannelTiming: Sendable {
    var entry: TimeInterval = 70       // begin -> final (60 s recording + 8 s finalization + slack)
    var result: TimeInterval = 30      // final or confirm -> next decisive reply
    var card: TimeInterval = 30        // confirm card shown -> button
    var total: TimeInterval = 165      // hard cap for one directive
    var closeGrace: TimeInterval = 1   // input closed -> SIGTERM after a normal end
    var killGrace: TimeInterval = 2    // SIGTERM -> SIGKILL
    static let standard = LiveChannelTiming()
}

/// Pure framing and validation. Nothing here touches processes or the UI.
enum LiveChannelWire {
    static let maxTextBytes = 4096
    static let maxFrameBytes = 16 * 1024  // one request line, escaping and newline included (launcher bound)
    static let maxReplyBytes = 16 * 1024
    static let maxReplies = 512
    static let maxLabelBytes = 512
    static let maxAmount = 999_999_999_999
    static let states: Set<String> = ["preview", "located", "confirm", "held", "stopped", "verified",
                                      "dispatched", "unknown", "error", "surveyed", "review"]
    static let kinds: Set<String> = ["set_amount", "submit", "flow", "locate", "scroll", "survey"]
    static let replyKeys: Set<String> = ["epoch", "state", "reason", "label", "amount", "previous", "row", "kind",
                                         "token", "window_frame", "target_frame", "number", "reference",
                                         "direction", "scroll_from", "scroll_to",
                                         "counts", "ordered", "mark_kind", "marks"]
    // Read-only survey (kind "survey"): closed-world shapes, no screen text or values.
    static let surveyRoles = ["button", "link", "search", "text", "checkbox", "radio", "popup"]  // fixed order
    static let surveyMaxCount = 200
    static let surveyMaxMarks = 12
    static let surveyMinSide = 4
    static let surveyOnlyKeys: Set<String> = ["counts", "ordered", "mark_kind", "marks"]
    static let surveyCountedKeys: Set<String> = ["epoch", "state", "reason", "kind", "counts", "ordered",
                                                 "window_frame"]
    static let surveyMarkedKeys: Set<String> = surveyCountedKeys.union(["mark_kind", "marks"])
    static let surveyPlainStates: Set<String> = ["held", "stopped", "error"]
    // Vertical scroll (kind "scroll"): closed-world shapes, nothing else rides along.
    static let scrollMax = 1000
    static let scrollStep = 100
    static let scrollDirections: Set<String> = ["top", "bottom", "up", "down"]
    static let scrollOnlyKeys: Set<String> = ["direction", "scroll_from", "scroll_to"]
    static let scrollConfirmKeys: Set<String> = ["epoch", "state", "reason", "kind", "token", "direction",
                                                 "scroll_from", "scroll_to", "window_frame", "target_frame"]
    static let scrollVerifiedKeys: Set<String> = ["epoch", "state", "reason", "kind", "direction",
                                                  "scroll_from", "scroll_to"]
    static let scrollPlainKeys: Set<String> = ["epoch", "state", "reason", "kind"]
    static let scrollPlainStates: Set<String> = ["held", "stopped", "error", "unknown"]
    // Agent review (state "review"): the runtime hands the final to the agent
    // panel for the person to review. Exactly epoch/state/reason, nothing else:
    // no kind, token, text, label or frame, so it carries nothing to act on.
    static let reviewReason = "agent_review"
    static let reviewKeys: Set<String> = ["epoch", "state", "reason"]

    /// The one legal target for `direction` from `from`, or nil when it would
    /// not move (already at that end) or the inputs are out of contract.
    static func scrollTarget(direction: String, from: Int) -> Int? {
        guard (0...scrollMax).contains(from) else { return nil }
        let to: Int
        switch direction {
        case "top": to = 0
        case "bottom": to = scrollMax
        case "up": to = max(from - scrollStep, 0)
        case "down": to = min(from + scrollStep, scrollMax)
        default: return nil
        }
        return to == from ? nil : to
    }
    static let environmentKeys = ["HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TZ"]

    static func isLowerHex(_ value: String, count: Int) -> Bool {
        let bytes = Array(value.utf8)
        return bytes.count == count && bytes.allSatisfy { (0x30...0x39).contains($0) || (0x61...0x66).contains($0) }
    }

    static func validBundle(_ bundle: String) -> Bool {
        let bytes = Array(bundle.utf8)
        func alnum(_ b: UInt8) -> Bool { (0x30...0x39).contains(b) || (0x41...0x5A).contains(b) || (0x61...0x7A).contains(b) }
        guard (1...255).contains(bytes.count), let first = bytes.first, alnum(first) else { return false }
        return bytes.allSatisfy { alnum($0) || $0 == 0x2E || $0 == 0x2D }
    }

    /// 32 lowercase hex from the system CSPRNG; nil (fail closed) if unavailable.
    static func newEpoch() -> String? {
        var bytes = [UInt8](repeating: 0, count: 16)
        guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { return nil }
        return bytes.map { String(format: "%02x", $0) }.joined()
    }

    /// The exact argv after argv[0]; nil when any value is refused.
    static func arguments(bundle: String, pid: pid_t, windowID: CGWindowID, epoch: String) -> [String]? {
        guard validBundle(bundle), pid > 0, windowID > 0, isLowerHex(epoch, count: 32) else { return nil }
        return ["live", bundle, String(pid), String(windowID), epoch]
    }

    /// Minimal, non-sensitive environment: fixed PATH plus locale/identity keys.
    static func environment(from inherited: [String: String]) -> [String] {
        var result = ["PATH=/usr/bin:/bin:/usr/sbin:/sbin"]
        for key in environmentKeys {
            if let value = inherited[key], !value.utf8.contains(0), value.utf8.count <= 1024 { result.append("\(key)=\(value)") }
        }
        return result
    }

    /// `reference`, when given, must be a 64-lowercase-hex locate digest; it
    /// rides only on partial/final text requests, never on confirm.
    static func textFrame(epoch: String, type: String, text: String, reference: String? = nil) -> Data? {
        guard type == "partial" || type == "final", text.utf8.count <= maxTextBytes else { return nil }
        var object = ["epoch": epoch, "type": type, "text": text]
        if let reference {
            guard isLowerHex(reference, count: 64) else { return nil }
            object["reference"] = reference
        }
        return line(object)
    }

    static func confirmFrame(epoch: String, token: String) -> Data? {
        guard isLowerHex(token, count: 32) else { return nil }
        return line(["epoch": epoch, "type": "confirm", "token": token])
    }

    private static func line(_ object: [String: String]) -> Data? {
        guard isLowerHex(object["epoch"] ?? "", count: 32),
              var data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]),
              !data.contains(0x0A), data.count + 1 <= maxFrameBytes else { return nil }
        data.append(0x0A)
        return data
    }

    private struct Refused: Error {}

    /// One reply line (without its newline) for `epoch`, or the fault it represents.
    static func parseReply(_ line: Data, epoch: String) -> Result<LiveReply, LiveChannelFault> {
        guard !line.isEmpty else { return .failure(.malformedReply) }
        guard line.count <= maxReplyBytes else { return .failure(.replyTooLarge) }
        guard let object = try? JSONSerialization.jsonObject(with: line, options: []),
              let dict = object as? [String: Any], Set(dict.keys).isSubset(of: replyKeys),
              let replyEpoch = dict["epoch"] as? String else { return .failure(.malformedReply) }
        guard replyEpoch == epoch else {
            return .failure(isLowerHex(replyEpoch, count: 32) ? .staleReply : .malformedReply)
        }
        do {
            guard let state = dict["state"] as? String, states.contains(state),
                  let reason = dict["reason"] as? String, validReason(reason) else { throw Refused() }
            let kind = try optionalString(dict["kind"])
            if let kind, !kinds.contains(kind) { throw Refused() }
            let token = try optionalString(dict["token"])
            if state == "confirm" {
                guard let token, isLowerHex(token, count: 32), kind != nil else { throw Refused() }
            } else if token != nil {
                throw Refused()
            }
            let label = try optionalString(dict["label"])
            if let label, !validLabel(label) { throw Refused() }
            let reference = try optionalString(dict["reference"])
            if let reference {
                guard state == "located", kind == "locate", isLowerHex(reference, count: 64) else { throw Refused() }
            }
            let keys = Set(dict.keys)
            if state == "review" || reason == reviewReason {
                // Closed-world both ways: "review" only as agent_review, and
                // agent_review never on any other state.
                guard state == "review", reason == reviewReason, keys == reviewKeys else { throw Refused() }
                return .success(LiveReply(state: state, reason: reason, kind: nil, token: nil, label: nil, amount: nil,
                                          previous: nil, row: nil, windowFrame: nil, targetFrame: nil, number: nil))
            }
            var survey: Survey?
            if state == "surveyed" || kind == "survey" {
                guard kind == "survey" else { throw Refused() }  // "surveyed" is the survey's own result only
                if state == "surveyed" {
                    switch reason {
                    case "survey_counted": guard keys == surveyCountedKeys else { throw Refused() }
                    case "survey_marked": guard keys == surveyMarkedKeys else { throw Refused() }
                    default: throw Refused()
                    }
                    let window = try integerFrame(dict["window_frame"])
                    survey = try parseSurvey(dict, marked: reason == "survey_marked", window: window)
                } else {
                    guard surveyPlainStates.contains(state), keys == scrollPlainKeys else { throw Refused() }
                }
            } else if !keys.isDisjoint(with: surveyOnlyKeys) {
                throw Refused()  // survey fields never ride on another kind or state
            }
            var direction: String?, scrollFrom: Int?, scrollTo: Int?
            if kind == "scroll" {
                switch state {
                case "confirm":
                    guard keys == scrollConfirmKeys, reason == "awaiting_scroll_confirmation" else { throw Refused() }
                case "verified":
                    guard keys == scrollVerifiedKeys, reason == "scroll_matched" else { throw Refused() }
                default:
                    guard scrollPlainStates.contains(state), keys == scrollPlainKeys else { throw Refused() }
                }
                if state == "confirm" || state == "verified" {
                    guard let code = dict["direction"] as? String, scrollDirections.contains(code),
                          let from = try integer(dict["scroll_from"], 0...scrollMax),
                          let to = try integer(dict["scroll_to"], 0...scrollMax),
                          scrollTarget(direction: code, from: from) == to else { throw Refused() }
                    direction = code; scrollFrom = from; scrollTo = to
                }
            } else if !keys.isDisjoint(with: scrollOnlyKeys) {
                throw Refused()  // scroll fields never ride on another kind or a kind-less frame
            }
            let windowFrame = try frame(dict["window_frame"]), targetFrame = try frame(dict["target_frame"])
            if kind == "scroll", state == "confirm", windowFrame == nil || targetFrame == nil { throw Refused() }
            return .success(LiveReply(
                state: state, reason: reason, kind: kind, token: token, label: label,
                amount: try integer(dict["amount"], 0...maxAmount),
                previous: try integer(dict["previous"], 0...maxAmount),
                row: try integer(dict["row"], 1...100_000),
                windowFrame: windowFrame, targetFrame: targetFrame,
                number: try integer(dict["number"], 0...9_999), reference: reference,
                direction: direction, scrollFrom: scrollFrom, scrollTo: scrollTo,
                surveyCounts: survey?.counts, surveyOrdered: survey?.ordered,
                markKind: survey?.markKind, marks: survey?.marks))
        } catch {
            return .failure(.malformedReply)
        }
    }

    private struct Survey {
        let counts: [String: Int]
        let ordered: [String]
        let markKind: String?
        let marks: [[Int]]?
    }

    /// counts: exactly the seven roles, 0...200 each. ordered: roles with a
    /// positive count, no duplicates, in the fixed role order. A marked survey
    /// adds one ordered role and 1...12 rows `[n, x, y, w, h]` of genuine ints,
    /// n strictly increasing within 1...min(12, count), each rect at least 4 pt
    /// a side, wholly inside the window, and overlapping no other.
    private static func parseSurvey(_ dict: [String: Any], marked: Bool, window: CGRect) throws -> Survey {
        guard let rawCounts = dict["counts"] as? [String: Any], Set(rawCounts.keys) == Set(surveyRoles) else {
            throw Refused()
        }
        var counts: [String: Int] = [:]
        for role in surveyRoles {
            guard let value = try integer(rawCounts[role], 0...surveyMaxCount) else { throw Refused() }
            counts[role] = value
        }
        guard let rawOrdered = dict["ordered"] as? [Any], rawOrdered.count <= surveyRoles.count else { throw Refused() }
        let ordered = try rawOrdered.map { item -> String in
            guard let role = item as? String, (counts[role] ?? 0) > 0 else { throw Refused() }
            return role
        }
        guard ordered == surveyRoles.filter(ordered.contains), Set(ordered).count == ordered.count else {
            throw Refused()
        }
        guard marked else { return Survey(counts: counts, ordered: ordered, markKind: nil, marks: nil) }
        guard let markKind = dict["mark_kind"] as? String, ordered.contains(markKind),
              let available = counts[markKind], available > 0 else { throw Refused() }
        let highest = min(surveyMaxMarks, available)
        guard let rawMarks = dict["marks"] as? [Any], (1...highest).contains(rawMarks.count) else { throw Refused() }
        var marks: [[Int]] = []
        for rawRow in rawMarks {
            guard let row = rawRow as? [Any], row.count == 5 else { throw Refused() }
            guard let n = try integer(row[0], 1...highest), n > (marks.last?[0] ?? 0),
                  let x = try integer(row[1], -1_000_000...1_000_000),
                  let y = try integer(row[2], -1_000_000...1_000_000),
                  let w = try integer(row[3], surveyMinSide...100_000),
                  let h = try integer(row[4], surveyMinSide...100_000),
                  Double(x) >= window.minX, Double(y) >= window.minY,
                  Double(x + w) <= window.maxX, Double(y + h) <= window.maxY else { throw Refused() }
            for other in marks where x < other[1] + other[3] && other[1] < x + w
                && y < other[2] + other[4] && other[2] < y + h {
                throw Refused()
            }
            marks.append([n, x, y, w, h])
        }
        return Survey(counts: counts, ordered: ordered, markKind: markKind, marks: marks)
    }

    static func validReason(_ reason: String) -> Bool {
        let bytes = Array(reason.utf8)
        guard (1...64).contains(bytes.count), let first = bytes.first, (0x61...0x7A).contains(first) else { return false }
        return bytes.allSatisfy { (0x61...0x7A).contains($0) || (0x30...0x39).contains($0) || $0 == 0x5F }
    }

    /// Display text only: bounded, no control or bidirectional override characters.
    static func validLabel(_ label: String) -> Bool {
        guard label.utf8.count <= maxLabelBytes else { return false }
        return label.unicodeScalars.allSatisfy { scalar in
            !(scalar.properties.generalCategory == .control || scalar.properties.generalCategory == .format
              || scalar.properties.generalCategory == .lineSeparator || scalar.properties.generalCategory == .paragraphSeparator)
        }
    }

    private static func optionalString(_ value: Any?) throws -> String? {
        guard let value else { return nil }
        guard let string = value as? String else { throw Refused() }
        return string
    }

    private static func number(_ value: Any) throws -> NSNumber {
        guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { throw Refused() }
        return number
    }

    private static func integer(_ value: Any?, _ range: ClosedRange<Int>) throws -> Int? {
        guard let value else { return nil }
        let number = try number(value)
        let type = String(cString: number.objCType)
        guard ["c", "s", "i", "l", "q", "C", "S", "I", "L", "Q"].contains(type),
              let result = Int(exactly: number.doubleValue), result == number.int64Value.toInt,
              range.contains(result) else { throw Refused() }
        return result
    }

    /// A survey's window: exactly four genuine JSON integers, read as the
    /// launcher's `intRect` and Python's `int_rect` read it. |x|, |y| at most
    /// 1_000_000 and 1...100_000 for width and height; never a bool, a
    /// fraction or an integral double such as 1.0.
    private static func integerFrame(_ value: Any?) throws -> CGRect {
        guard let array = value as? [Any], array.count == 4,
              let x = try integer(array[0], -1_000_000...1_000_000),
              let y = try integer(array[1], -1_000_000...1_000_000),
              let w = try integer(array[2], 1...100_000),
              let h = try integer(array[3], 1...100_000) else { throw Refused() }
        return CGRect(x: x, y: y, width: w, height: h)
    }

    private static func frame(_ value: Any?) throws -> CGRect? {
        guard let value else { return nil }
        guard let array = value as? [Any], array.count == 4 else { throw Refused() }
        let values = try array.map { item -> Double in
            let double = try number(item).doubleValue
            guard double.isFinite, abs(double) <= 1_000_000 else { throw Refused() }
            return double
        }
        guard values[2] > 0, values[3] > 0, values[2] <= 100_000, values[3] <= 100_000 else { throw Refused() }
        return CGRect(x: values[0], y: values[1], width: values[2], height: values[3])
    }
}

private extension Int64 {
    var toInt: Int? { Int(exactly: self) }
}

/// How the channel decides which executable it may run. Production derives it
/// from the app's own signing team; only the testing build can substitute it.
struct LiveChannelTrust: Sendable {
    /// Resolved launcher path to spawn, or why there is none.
    let resolve: @Sendable () -> Result<String, LiveChannelFault>
    /// Is the running, still-unreaped child `pid` the trusted launcher at `path`?
    let verify: @Sendable (pid_t, String) -> Bool

    static func production(root: URL) -> LiveChannelTrust {
        LiveChannelTrust(resolve: { LiveChannelLaunch.resolveSignedLauncher(root: root) },
                         verify: { pid, path in LiveChannelLaunch.verifyRunning(pid: pid, path: path) })
    }
}

/// Process-level work. All of it is nonisolated and runs off the main thread.
enum LiveChannelLaunch {
    static let launcherIdentifier = "open330.haejo"

    static func requirement() -> Result<SecRequirement, LiveChannelFault> {
        guard let team = HaejoSigning.ownTeam(),
              let text = HaejoSigning.requirement(identifier: launcherIdentifier, team: team) else {
            return .failure(.signingUnavailable)
        }
        var requirement: SecRequirement?
        guard SecRequirementCreateWithString(text as CFString, [], &requirement) == errSecSuccess,
              let requirement else { return .failure(.signingUnavailable) }
        return .success(requirement)
    }

    static func realPath(_ path: String) -> String? {
        guard let resolved = realpath(path, nil) else { return nil }
        defer { free(resolved) }
        return String(cString: resolved)
    }

    /// `<root>/launcher/haejo`, fully resolved, inside the resolved root, a
    /// regular file, and statically signed as our team's launcher.
    static func resolveSignedLauncher(root: URL) -> Result<String, LiveChannelFault> {
        guard root.isFileURL, root.path.hasPrefix("/"), let base = realPath(root.path),
              let path = realPath(root.appendingPathComponent("launcher/haejo").path),
              path.hasPrefix(base == "/" ? "/" : base + "/") else { return .failure(.launcherUntrusted) }
        var info = stat()
        guard lstat(path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { return .failure(.launcherUntrusted) }
        let requirement: SecRequirement
        switch Self.requirement() {
        case .success(let value): requirement = value
        case .failure(let fault): return .failure(fault)
        }
        var code: SecStaticCode?
        guard SecStaticCodeCreateWithPath(URL(fileURLWithPath: path) as CFURL, [], &code) == errSecSuccess,
              let code else { return .failure(.launcherUntrusted) }
        let flags = SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures)
        guard SecStaticCodeCheckValidity(code, flags, requirement) == errSecSuccess else {
            return .failure(.launcherUntrusted)
        }
        return .success(path)
    }

    /// The kernel's view of our own unreaped child: same executable path and a
    /// valid dynamic signature that satisfies the launcher requirement.
    static func verifyRunning(pid: pid_t, path: String) -> Bool {
        guard pid > 0, executablePath(pid) == path, case .success(let requirement) = Self.requirement() else { return false }
        var code: SecCode?
        guard SecCodeCopyGuestWithAttributes(nil, [kSecGuestAttributePid: NSNumber(value: pid)] as CFDictionary,
                                             [], &code) == errSecSuccess, let code else { return false }
        return SecCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSStrictValidate), requirement) == errSecSuccess
    }

    static func executablePath(_ pid: pid_t) -> String? {
        var buffer = [UInt8](repeating: 0, count: 4 * Int(MAXPATHLEN))
        let length = Int(proc_pidpath(pid, &buffer, UInt32(buffer.count)))
        guard length > 0, length <= buffer.count, !buffer[0..<length].contains(0) else { return nil }
        return realPath(String(decoding: buffer[0..<length], as: UTF8.self))
    }

    struct Spawned: Sendable {
        let pid: pid_t
        let path: String   // the resolved launcher path that was spawned
        let input: Int32   // our write end of the child's stdin, nonblocking, no SIGPIPE
        let output: Int32  // our read end of the child's stdout, nonblocking
    }

    /// posix_spawn with only stdin/stdout pipes and stderr to /dev/null; every
    /// other descriptor closed, signal state reset, cwd "/".
    static func spawn(path: String, arguments: [String], environment: [String]) -> Spawned? {
        var input: [Int32] = [-1, -1], output: [Int32] = [-1, -1]
        guard pipe(&input) == 0 else { return nil }
        guard pipe(&output) == 0 else { close(input[0]); close(input[1]); return nil }
        let all = input + output
        func closeAll() { for fd in all { close(fd) } }
        for fd in all { _ = fcntl(fd, F_SETFD, FD_CLOEXEC) }
        // A descriptor already at 0...2 would be left close-on-exec by dup2.
        guard all.allSatisfy({ $0 > 2 }) else { closeAll(); return nil }

        var actions: posix_spawn_file_actions_t?
        var attributes: posix_spawnattr_t?
        guard posix_spawn_file_actions_init(&actions) == 0 else { closeAll(); return nil }
        defer { posix_spawn_file_actions_destroy(&actions) }
        guard posix_spawnattr_init(&attributes) == 0 else { closeAll(); return nil }
        defer { posix_spawnattr_destroy(&attributes) }
        var defaults = sigset_t(), mask = sigset_t()
        sigfillset(&defaults); sigemptyset(&mask)
        let flags = Int16(POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK)
        guard posix_spawn_file_actions_adddup2(&actions, input[0], 0) == 0,
              posix_spawn_file_actions_adddup2(&actions, output[1], 1) == 0,
              posix_spawn_file_actions_addopen(&actions, 2, "/dev/null", O_WRONLY, 0) == 0,
              posix_spawn_file_actions_addchdir(&actions, "/") == 0,
              posix_spawnattr_setsigdefault(&attributes, &defaults) == 0,
              posix_spawnattr_setsigmask(&attributes, &mask) == 0,
              posix_spawnattr_setflags(&attributes, flags) == 0 else { closeAll(); return nil }

        let argv: [UnsafeMutablePointer<CChar>?] = ([path] + arguments).map { strdup($0) } + [nil]
        let envp: [UnsafeMutablePointer<CChar>?] = environment.map { strdup($0) } + [nil]
        defer { for pointer in argv + envp { free(pointer) } }
        guard !argv.dropLast().contains(nil), !envp.dropLast().contains(nil) else { closeAll(); return nil }
        var pid: pid_t = 0
        let status = posix_spawn(&pid, path, &actions, &attributes, argv, envp)
        close(input[0]); close(output[1])
        guard status == 0, pid > 0 else { close(input[1]); close(output[0]); return nil }
        let writer = input[1], reader = output[0]
        let configured = fcntl(writer, F_SETFL, fcntl(writer, F_GETFL) | O_NONBLOCK) == 0
            && fcntl(writer, F_SETNOSIGPIPE, 1) == 0
            && fcntl(reader, F_SETFL, fcntl(reader, F_GETFL) | O_NONBLOCK) == 0
        guard configured else {
            close(writer); close(reader)
            discard(pid)
            return nil
        }
        return Spawned(pid: pid, path: path, input: writer, output: reader)
    }

    /// Kill and reap a child we spawned but will not use. Blocking; off-main only.
    static func discard(_ pid: pid_t) {
        kill(pid, SIGKILL)
        var status: Int32 = 0
        while waitpid(pid, &status, 0) == -1 && errno == EINTR {}
    }
}

/// One spawned launcher. Signals go only to `pid` and only before it is reaped.
@MainActor
final class LiveChannelChild {
    static var unreaped: [pid_t: LiveChannelChild] = [:]

    let pid: pid_t
    let path: String
    private var input: Int32
    private var output: Int32
    private let timing: LiveChannelTiming
    private var readSource: DispatchSourceRead?
    private var writeSource: DispatchSourceWrite?
    private var writeSuspended = false
    private var exitSource: DispatchSourceProcess?
    private(set) var reaped = false
    private var stopping = false
    private var onOutput: ((Data?) -> Void)?
    private var onWritable: (() -> Void)?

    init(_ spawned: LiveChannelLaunch.Spawned, timing: LiveChannelTiming) {
        pid = spawned.pid; path = spawned.path; input = spawned.input; output = spawned.output; self.timing = timing
        Self.unreaped[pid] = self
        let exit = DispatchSource.makeProcessSource(identifier: pid, eventMask: .exit, queue: .main)
        exit.setEventHandler { [weak self] in MainActor.assumeIsolated { _ = self?.reap() } }
        exit.activate()
        exitSource = exit
        _ = reap()
    }

    var inputOpen: Bool { input >= 0 }

    /// Deliver stdout chunks (nil = EOF or read error) on the main actor.
    func startReading(_ handler: @escaping (Data?) -> Void) {
        guard output >= 0, readSource == nil else { return }
        onOutput = handler
        let fd = output
        let source = DispatchSource.makeReadSource(fileDescriptor: fd, queue: .main)
        source.setEventHandler { [weak self] in MainActor.assumeIsolated { self?.readAvailable() } }
        source.setCancelHandler { close(fd) }
        readSource = source
        source.activate()
    }

    private func readAvailable() {
        guard output >= 0, let handler = onOutput else { return }
        var buffer = [UInt8](repeating: 0, count: 64 * 1024)
        let count = read(output, &buffer, buffer.count)
        if count > 0 {
            handler(Data(buffer[0..<count]))
        } else if count == 0 || (errno != EAGAIN && errno != EINTR) {
            onOutput = nil
            handler(nil)
        }
    }

    enum WriteOutcome { case wrote(Int), wouldBlock, failed }

    func write(_ data: Data) -> WriteOutcome {
        guard input >= 0, !data.isEmpty else { return .failed }
        while true {
            let count = data.withUnsafeBytes { Darwin.write(input, $0.baseAddress, $0.count) }
            if count >= 0 { return .wrote(count) }
            if errno == EINTR { continue }
            return errno == EAGAIN ? .wouldBlock : .failed
        }
    }

    /// Call `handler` on the main actor when stdin can take more bytes.
    func whenWritable(_ handler: @escaping () -> Void) {
        guard input >= 0 else { return }
        onWritable = handler
        if let writeSource {
            if writeSuspended { writeSuspended = false; writeSource.resume() }
            return
        }
        let fd = input
        let source = DispatchSource.makeWriteSource(fileDescriptor: fd, queue: .main)
        source.setEventHandler { [weak self] in MainActor.assumeIsolated { self?.onWritable?() } }
        source.setCancelHandler { close(fd) }
        writeSource = source
        source.activate()
    }

    func writableNotNeeded() {
        onWritable = nil
        if let writeSource, !writeSuspended { writeSuspended = true; writeSource.suspend() }
    }

    func closeInput() {
        guard input >= 0 else { return }
        let fd = input
        input = -1; onWritable = nil
        if let source = writeSource {
            writeSource = nil
            if writeSuspended { writeSuspended = false; source.resume() }
            source.cancel()  // its cancel handler closes fd
        } else {
            close(fd)
        }
    }

    private func closeOutput() {
        guard output >= 0 else { return }
        let fd = output
        output = -1; onOutput = nil
        if let source = readSource { readSource = nil; source.cancel() } else { close(fd) }
    }

    /// Close both pipes and make sure this exact process ends. `immediate`
    /// sends SIGTERM now; otherwise the child first gets `closeGrace` to exit on EOF.
    func stop(immediate: Bool) {
        closeInput(); closeOutput()
        guard !stopping else { if immediate { signal(SIGTERM) }; return }
        stopping = true
        let term = immediate ? 0 : timing.closeGrace
        if immediate { signal(SIGTERM) } else { after(term) { $0.signal(SIGTERM) } }
        after(term + timing.killGrace) { $0.signal(SIGKILL) }
        for step in 1...40 { after(term + timing.killGrace + Double(step) * 0.25) { _ = $0.reap() } }
    }

    private func after(_ delay: TimeInterval, _ body: @escaping (LiveChannelChild) -> Void) {
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [self] in
            MainActor.assumeIsolated { if !self.reaped { body(self) } }
        }
    }

    private func signal(_ value: Int32) {
        guard !reap() else { return }
        kill(pid, value)  // still our unreaped child: this pid cannot be reused
    }

    /// Nonblocking reap; true once the child is gone (or no longer ours).
    @discardableResult
    func reap() -> Bool {
        if reaped { return true }
        var status: Int32 = 0
        let result = waitpid(pid, &status, WNOHANG)
        guard result == pid || (result == -1 && errno == ECHILD) else { return false }
        // Pipes stay open: replies written before exit are still read to EOF.
        reaped = true
        exitSource?.cancel(); exitSource = nil
        Self.unreaped[pid] = nil
        return true
    }
}

/// Request frames waiting for the child's stdin. A frame that has started
/// writing is never replaced or extended; only queued, unstarted partials
/// coalesce, so a newer partial or final cannot join an older frame.
struct LiveChannelOutbox {
    enum Kind { case partial, final, confirm }
    private(set) var started = Data()  // unwritten remainder of the frame in flight
    private var queued: [(kind: Kind, data: Data)] = []

    var count: Int { queued.count + (started.isEmpty ? 0 : 1) }

    mutating func partial(_ frame: Data) {
        if queued.last?.kind == .partial { queued[queued.count - 1].data = frame } else { queued.append((.partial, frame)) }
    }
    mutating func final(_ frame: Data) {
        queued.removeAll { $0.kind == .partial }
        queued.append((.final, frame))
    }
    mutating func confirm(_ frame: Data) { queued.append((.confirm, frame)) }

    /// Bytes to write next: the started remainder, else the next whole frame.
    mutating func next() -> Data? {
        if started.isEmpty, !queued.isEmpty { started = queued.removeFirst().data }
        return started.isEmpty ? nil : started
    }
    mutating func wrote(_ count: Int) { started.removeFirst(min(max(count, 0), started.count)) }
    mutating func clear() { started = Data(); queued.removeAll() }
}

/// Set once a directive is invalidated; read by its background launch work.
final class LiveChannelTicket: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false
    var cancelled: Bool { lock.withLock { value } }
    func cancel() { lock.withLock { value = true } }
}

@MainActor
private final class LiveChannelSession {
    let id: UInt64
    let onReply: (LiveReply) -> Void
    let ticket = LiveChannelTicket()
    var epoch = ""
    var child: LiveChannelChild?
    var closed = false
    var outbox = LiveChannelOutbox()
    var reference: String?  // RAM only, this directive only
    var finalQueued = false
    var draining = false    // a write failed: only an error/stopped already in the pipe still counts
    var cardToken: String?
    var cardKind: String?   // kind of the one card shown; later replies may not name another
    var cardScroll: (direction: String, from: Int, to: Int)?  // a scroll card's exact move
    var tokenConsumed = false
    var replies = 0
    var buffer = Data()
    var phase: UInt64 = 0

    init(id: UInt64, onReply: @escaping (LiveReply) -> Void) {
        self.id = id; self.onReply = onReply
    }
}

@MainActor
final class LiveChannel {
    private let trust: LiveChannelTrust
    private let timing: LiveChannelTiming
    private var current: LiveChannelSession?
    private var counter: UInt64 = 0
    private var usedEpochs = Set<String>()

    /// `root` is the runtime root that holds `launcher/haejo`.
    init(root: URL) {
        trust = .production(root: root)
        timing = .standard
    }

    #if HAEJO_LIVE_CHANNEL_TESTING
    init(testingTrust: LiveChannelTrust, timing: LiveChannelTiming) {
        trust = testingTrust
        self.timing = timing
    }
    var testingEpoch: String? { current?.epoch }
    var testingChildPID: pid_t? { current?.child?.pid }
    var testingOutboxCount: Int { current?.outbox.count ?? 0 }
    #endif

    /// Start a new directive; any previous one is invalidated and its process ended.
    func begin(bundle: String, pid: pid_t, windowID: CGWindowID, onReply: @escaping (LiveReply) -> Void) {
        cancel()
        counter &+= 1
        let session = LiveChannelSession(id: counter, onReply: onReply)
        current = session
        guard pid != getpid(), let epoch = freshEpoch() else {
            failSoon(session, pid == getpid() ? .invalidTarget : .epochUnavailable); return
        }
        guard let arguments = LiveChannelWire.arguments(bundle: bundle, pid: pid, windowID: windowID, epoch: epoch) else {
            failSoon(session, .invalidTarget); return
        }
        session.epoch = epoch
        arm(session, timing.entry, .expired)
        let total = timing.total
        DispatchQueue.main.asyncAfter(deadline: .now() + total) { [weak self, weak session] in
            MainActor.assumeIsolated {
                guard let self, let session else { return }
                self.fail(session, .timeout)
            }
        }
        let trust = self.trust, ticket = session.ticket
        let environment = LiveChannelWire.environment(from: ProcessInfo.processInfo.environment)
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let outcome: Result<LiveChannelLaunch.Spawned, LiveChannelFault>
            switch trust.resolve() {
            case .failure(let fault): outcome = .failure(fault)
            case .success(let path):
                // Invalidated while checking: never start a launcher for it.
                guard !ticket.cancelled else { return }
                if let spawned = LiveChannelLaunch.spawn(path: path, arguments: arguments, environment: environment) {
                    let trusted = trust.verify(spawned.pid, path)
                    if trusted && !ticket.cancelled {
                        outcome = .success(spawned)
                    } else {
                        close(spawned.input); close(spawned.output)
                        LiveChannelLaunch.discard(spawned.pid)
                        guard !ticket.cancelled else { return }
                        outcome = .failure(.launcherUntrusted)
                    }
                } else {
                    outcome = .failure(.launchFailed)
                }
            }
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let self else {
                        if case .success(let spawned) = outcome {
                            LiveChannelChild(spawned, timing: .standard).stop(immediate: true)
                        }
                        return
                    }
                    self.launched(session, outcome)
                }
            }
        }
    }

    /// Nonblocking preview text; coalesced, dropped after final or when oversize.
    /// Attach a previous locate digest to this directive's partial/final text
    /// requests. Call right after `begin`; it applies to the current directive
    /// only, ends with it, and a malformed value attaches nothing.
    func setLocateReference(_ value: String?) {
        guard let session = current, !session.closed, !session.finalQueued else { return }
        session.reference = value.flatMap { LiveChannelWire.isLowerHex($0, count: 64) ? $0 : nil }
    }

    func partial(_ text: String) {
        guard let session = current, !session.closed, !session.draining, !session.finalQueued, !text.isEmpty,
              let frame = LiveChannelWire.textFrame(epoch: session.epoch, type: "partial", text: text,
                                                    reference: session.reference) else { return }
        session.outbox.partial(frame)
        flush(session)
    }

    /// The one final utterance of this directive. A second one invalidates it.
    func final(_ text: String) {
        guard let session = current, !session.closed, !session.draining else { return }
        guard !session.finalQueued else { fail(session, .secondFinal); return }
        guard let frame = LiveChannelWire.textFrame(epoch: session.epoch, type: "final", text: text,
                                                    reference: session.reference) else {
            fail(session, .inputTooLong); return
        }
        session.finalQueued = true
        session.outbox.final(frame)
        arm(session, timing.result, .timeout)
        flush(session)
    }

    /// The person pressed the card's button. Only the token of the one card
    /// shown for this directive is sent, once; anything else is ignored.
    func confirm(token: String) {
        guard let session = current, !session.closed, !session.draining, !session.tokenConsumed,
              let card = session.cardToken, card == token, let child = session.child,
              let frame = LiveChannelWire.confirmFrame(epoch: session.epoch, token: token) else { return }
        session.tokenConsumed = true
        session.cardToken = nil
        arm(session, timing.result, .timeout)
        let trust = self.trust, pid = child.pid, path = child.path
        // Recheck the exact, still-unreaped child's identity before sending the approval.
        DispatchQueue.global(qos: .userInitiated).async { [weak self, weak session, weak child] in
            let trusted = trust.verify(pid, path)
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let self, let session, let child, self.current === session, !session.closed,
                          !session.draining, session.child === child, !child.reaped else { return }
                    guard trusted else { self.fail(session, .launcherUntrusted); return }
                    session.outbox.confirm(frame)
                    self.flush(session)
                }
            }
        }
    }

    /// Invalidate the current directive and end its process. No reply is sent.
    func cancel() {
        guard let session = current else { return }
        end(session, immediate: true)
    }

    // MARK: lifecycle

    private func freshEpoch() -> String? {
        for _ in 0..<4 {
            guard let epoch = LiveChannelWire.newEpoch() else { return nil }
            if usedEpochs.count >= 4096 { usedEpochs.removeAll() }
            if usedEpochs.insert(epoch).inserted { return epoch }
        }
        return nil
    }

    private func launched(_ session: LiveChannelSession, _ outcome: Result<LiveChannelLaunch.Spawned, LiveChannelFault>) {
        switch outcome {
        case .failure(let fault):
            fail(session, fault)
        case .success(let spawned):
            let child = LiveChannelChild(spawned, timing: timing)
            guard current === session, !session.closed else { child.stop(immediate: true); return }
            session.child = child
            child.startReading { [weak self, weak session] chunk in
                guard let self, let session else { return }
                self.received(session, chunk)
            }
            flush(session)
        }
    }

    private func end(_ session: LiveChannelSession, immediate: Bool) {
        guard !session.closed else { return }
        session.closed = true
        session.ticket.cancel()
        session.phase &+= 1
        session.outbox.clear(); session.buffer = Data(); session.reference = nil
        session.cardToken = nil
        if current === session { current = nil }
        session.child?.stop(immediate: immediate)
    }

    private func fail(_ session: LiveChannelSession, _ fault: LiveChannelFault) {
        guard current === session, !session.closed else { return }
        end(session, immediate: true)
        session.onReply(.failure(fault))
    }

    private func failSoon(_ session: LiveChannelSession, _ fault: LiveChannelFault) {
        DispatchQueue.main.async { [weak self, weak session] in
            MainActor.assumeIsolated {
                guard let self, let session else { return }
                self.fail(session, fault)
            }
        }
    }

    /// Replace the phase deadline.
    private func arm(_ session: LiveChannelSession, _ seconds: TimeInterval, _ fault: LiveChannelFault) {
        session.phase &+= 1
        let phase = session.phase
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self, weak session] in
            MainActor.assumeIsolated {
                guard let self, let session, session.phase == phase else { return }
                self.fail(session, fault)
            }
        }
    }

    // MARK: writing

    private func flush(_ session: LiveChannelSession) {
        guard current === session, !session.closed, let child = session.child, child.inputOpen else { return }
        while true {
            guard let bytes = session.outbox.next() else { child.writableNotNeeded(); return }
            switch child.write(bytes) {
            case .wrote(let count):
                session.outbox.wrote(count)
            case .wouldBlock:
                child.whenWritable { [weak self, weak session] in
                    guard let self, let session else { return }
                    self.flush(session)
                }
                return
            case .failed:
                drain(session, child); return
            }
        }
    }

    /// The child stopped reading, often because it already answered error or
    /// stopped. Write nothing more and read what it left for at most
    /// `closeGrace`; EOF or that bound is then `channelClosed`. The phase and
    /// total deadlines keep running and are never replaced here.
    private func drain(_ session: LiveChannelSession, _ child: LiveChannelChild) {
        guard !session.draining else { return }
        session.draining = true
        session.outbox.clear()
        child.closeInput()
        DispatchQueue.main.asyncAfter(deadline: .now() + timing.closeGrace) { [weak self, weak session] in
            MainActor.assumeIsolated {
                guard let self, let session else { return }
                self.fail(session, .channelClosed)
            }
        }
    }

    // MARK: reading

    // Any of these after the final ends the directive. `dispatched` is final
    // too: a delivered click is never verified later.
    // `review` is a terminal hand-off to the agent panel: only right after the
    // final and before any card, never after a card or a press.
    private static let decisiveAfterFinal: Set<String> = ["located", "held", "dispatched", "verified", "unknown",
                                                          "error", "stopped", "surveyed", "review"]
    private static let decisiveBeforeFinal: Set<String> = ["error", "stopped"]
    // While a card is on screen nothing may replace it; after the press only outcomes count.
    private static let whileCard: Set<String> = ["error", "stopped"]
    private static let afterPress: Set<String> = ["dispatched", "verified", "unknown", "error", "stopped"]

    private func received(_ session: LiveChannelSession, _ chunk: Data?) {
        guard current === session, !session.closed else { return }
        // Every decisive reply already ended the session; EOF here is always a
        // drop. After a press the controller reads channel_closed as uncertain.
        guard let chunk else { fail(session, .channelClosed); return }
        session.buffer.append(chunk)
        while let newline = session.buffer.firstIndex(of: 0x0A) {
            let line = Data(session.buffer[session.buffer.startIndex..<newline])
            session.buffer.removeSubrange(session.buffer.startIndex...newline)
            handle(session, line)
            guard current === session, !session.closed else { return }
        }
        if session.buffer.count > LiveChannelWire.maxReplyBytes { fail(session, .replyTooLarge) }
    }

    private func handle(_ session: LiveChannelSession, _ line: Data) {
        session.replies += 1
        guard session.replies <= LiveChannelWire.maxReplies else { fail(session, .tooManyReplies); return }
        let reply: LiveReply
        switch LiveChannelWire.parseReply(line, epoch: session.epoch) {
        case .failure(let fault): fail(session, fault); return
        case .success(let value): reply = value
        }
        if session.draining, reply.state != "error", reply.state != "stopped" { return }
        let allowed: Bool
        if session.tokenConsumed {
            allowed = Self.afterPress.contains(reply.state)
        } else if session.cardToken != nil {
            allowed = Self.whileCard.contains(reply.state)
        } else if reply.state == "confirm" || reply.state == "surveyed" || reply.state == "review" {
            allowed = session.finalQueued  // one card, survey or review, only for the final
        } else {
            allowed = reply.state != "dispatched" && reply.state != "verified"
        }
        guard allowed, kindConsistent(session, reply) else { fail(session, .unexpectedReply); return }
        if reply.state == "confirm" {
            session.cardToken = reply.token
            session.cardKind = reply.kind
            if let direction = reply.direction, let from = reply.scrollFrom, let to = reply.scrollTo {
                session.cardScroll = (direction, from, to)
            }
            arm(session, timing.card, .expired)
        }
        let decisive = session.finalQueued ? Self.decisiveAfterFinal : Self.decisiveBeforeFinal
        if decisive.contains(reply.state) { end(session, immediate: false) }
        session.onReply(reply)
    }

    /// Once a card is shown, a reply may name only that card's kind (or none,
    /// for a plain failure). A scroll card's outcome is never a bare or
    /// borrowed success: verified must be the scroll frame, dispatched never comes.
    private func kindConsistent(_ session: LiveChannelSession, _ reply: LiveReply) -> Bool {
        guard session.cardToken != nil || session.tokenConsumed else { return true }
        if let kind = reply.kind, kind != session.cardKind { return false }
        if session.cardKind == "scroll" {
            if reply.state == "dispatched" { return false }
            if reply.state == "verified" {
                guard reply.kind == "scroll", let card = session.cardScroll, reply.direction == card.direction,
                      reply.scrollFrom == card.from, reply.scrollTo == card.to else { return false }
            }
        }
        return true
    }
}

// MARK: - Safari tab watch

// A private, one-shot bridge from the menu app to one signed launcher process
// (`launcher/haejo live-tab-watch <bundle> <pid> <windowID>`) that answers a
// single yes/no question: is the Safari tab this directive started on still
// the selected tab of that exact window? It reuses the channel's strict signed
// launch, running-identity check and child lifecycle; it never touches the
// existing Live wire, carries no user text, URL, title or screen content, and
// keeps nothing after it ends.
//
// Single raw bytes, nothing else: app -> child `B` once after the running
// child is verified; child -> app `R` ready or `U` unavailable. On the one
// check, app -> child `C` (after re-verifying the child); child -> app `Y`
// same tab, `N` changed or `U` unavailable. `true` only after exactly `R`
// then `Y`; any other byte, extra or early byte, EOF, death, timeout, refusal
// or cancellation is `false`. A monitor is one-shot: one `begin`, one `check`;
// `stop` (or a second `begin`) ends it for good.

@MainActor
final class LiveSafariMonitor {
    struct Timing: Sendable {
        var launch: TimeInterval = 2.5     // begin -> R (resolve, spawn, verify, B, ready)
        var check: TimeInterval = 1.5      // check sent (re-verify + C) -> Y/N/U
        var lifetime: TimeInterval = 90    // hard cap for the whole monitor
        var closeGrace: TimeInterval = 0.2
        var killGrace: TimeInterval = 1
        static let standard = Timing()
    }

    static let bundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]
    static let command = "live-tab-watch"

    /// The exact argv after argv[0]; nil when any value is refused.
    static func arguments(bundle: String, pid: pid_t, windowID: CGWindowID) -> [String]? {
        guard bundles.contains(bundle), LiveChannelWire.validBundle(bundle), pid > 0, windowID > 0 else { return nil }
        return [command, bundle, String(pid), String(windowID)]
    }

    private let trust: LiveChannelTrust
    private let timing: Timing
    private var watch: LiveSafariWatch?
    private var used = false

    /// `root` is the runtime root that holds `launcher/haejo`.
    init(root: URL) {
        trust = .production(root: root)
        timing = .standard
    }

    #if HAEJO_LIVE_SAFARI_MONITOR_TESTING
    init(testingMonitorTrust: LiveChannelTrust, timing: Timing) {
        trust = testingMonitorTrust
        self.timing = timing
    }
    var testingChildPID: pid_t? { watch?.child?.pid }
    #endif

    /// Start watching. Refused targets, a second call, or a call after `stop`
    /// leave the monitor ended: every check then answers `false`.
    func begin(bundle: String, pid: pid_t, windowID: CGWindowID) {
        guard !used else { stop(); return }
        used = true
        let watch = LiveSafariWatch(trust: trust, timing: timing)
        self.watch = watch
        guard pid != getpid(), let arguments = Self.arguments(bundle: bundle, pid: pid, windowID: windowID) else {
            watch.finish(false); return
        }
        watch.start(arguments: arguments)
    }

    /// The one check. Answered once, always asynchronously on the main actor.
    func check(_ completion: @escaping @MainActor (Bool) -> Void) {
        guard let watch else { LiveSafariWatch.deliver(completion, false); return }
        watch.check(completion)
    }

    /// End the monitor and its process; a pending check answers `false`. Final.
    func stop() {
        used = true
        watch?.finish(false)
    }
}

@MainActor
private final class LiveSafariDelivery {
    let completion: @MainActor (Bool) -> Void
    init(_ completion: @escaping @MainActor (Bool) -> Void) { self.completion = completion }
}

@MainActor
private final class LiveSafariWatch {
    private enum Byte {
        static let begin: UInt8 = 0x42        // B
        static let ready: UInt8 = 0x52        // R
        static let unavailable: UInt8 = 0x55  // U
        static let check: UInt8 = 0x43        // C
        static let same: UInt8 = 0x59         // Y
        static let changed: UInt8 = 0x4E      // N
    }
    private enum Phase { case launching, awaitingReady, ready, verifying, answering, ended }

    private let trust: LiveChannelTrust
    private let timing: LiveSafariMonitor.Timing
    private let childTiming: LiveChannelTiming
    private let ticket = LiveChannelTicket()
    private var phase = Phase.launching
    private(set) var child: LiveChannelChild?
    private var pending: (@MainActor (Bool) -> Void)?
    private var checkRequested = false

    init(trust: LiveChannelTrust, timing: LiveSafariMonitor.Timing) {
        self.trust = trust
        self.timing = timing
        var child = LiveChannelTiming.standard
        child.closeGrace = timing.closeGrace
        child.killGrace = timing.killGrace
        childTiming = child
    }

    static func deliver(_ completion: @escaping @MainActor (Bool) -> Void, _ value: Bool) {
        let box = LiveSafariDelivery(completion)
        DispatchQueue.main.async { MainActor.assumeIsolated { box.completion(value) } }
    }

    func start(arguments: [String]) {
        guard phase == .launching else { return }
        arm(.launch, timing.launch)
        arm(.lifetime, timing.lifetime)
        let trust = self.trust, ticket = self.ticket, childTiming = self.childTiming
        let environment = LiveChannelWire.environment(from: ProcessInfo.processInfo.environment)
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var spawned: LiveChannelLaunch.Spawned?
            if !ticket.cancelled, case .success(let path) = trust.resolve() {
                guard !ticket.cancelled else { return }  // ended while checking: never start a launcher
                if let started = LiveChannelLaunch.spawn(path: path, arguments: arguments, environment: environment) {
                    if trust.verify(started.pid, path) && !ticket.cancelled {
                        spawned = started
                    } else {
                        close(started.input); close(started.output)
                        LiveChannelLaunch.discard(started.pid)
                    }
                }
            }
            let outcome = spawned
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let self else {
                        if let outcome { LiveChannelChild(outcome, timing: childTiming).stop(immediate: true) }
                        return
                    }
                    guard let outcome else { self.finish(false); return }
                    self.launched(outcome)
                }
            }
        }
    }

    func check(_ completion: @escaping @MainActor (Bool) -> Void) {
        guard phase != .ended, !checkRequested else { Self.deliver(completion, false); return }
        checkRequested = true
        pending = completion
        if phase == .ready { sendCheck() }
        // Otherwise it waits for R, bounded by the launch deadline.
    }

    /// End once: close pipes, terminate the exact child, answer a pending check.
    func finish(_ result: Bool) {
        guard phase != .ended else { return }
        phase = .ended
        ticket.cancel()
        child?.stop(immediate: true)
        child = nil
        let completion = pending
        pending = nil
        if let completion { Self.deliver(completion, result) }
    }

    private func launched(_ spawned: LiveChannelLaunch.Spawned) {
        let child = LiveChannelChild(spawned, timing: childTiming)
        guard phase == .launching else { child.stop(immediate: true); return }
        self.child = child
        child.startReading { [weak self] chunk in self?.received(chunk) }
        guard case .wrote(1) = child.write(Data([Byte.begin])) else { finish(false); return }
        phase = .awaitingReady
    }

    private func sendCheck() {
        guard phase == .ready, let child else { finish(false); return }
        phase = .verifying
        arm(.check, timing.check)
        let trust = self.trust, pid = child.pid, path = child.path
        // Recheck the exact, still-unreaped child's identity before asking.
        DispatchQueue.global(qos: .userInitiated).async { [weak self, weak child] in
            let trusted = trust.verify(pid, path)
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let self, self.phase == .verifying else { return }
                    guard trusted, let child, self.child === child, !child.reaped,
                          case .wrote(1) = child.write(Data([Byte.check])) else { self.finish(false); return }
                    self.phase = .answering
                }
            }
        }
    }

    private func received(_ chunk: Data?) {
        guard phase != .ended else { return }
        // EOF, a read error, or more than one byte at once: fail closed.
        guard let chunk, chunk.count == 1, let byte = chunk.first else { finish(false); return }
        switch (phase, byte) {
        case (.awaitingReady, Byte.ready):
            phase = .ready
            if checkRequested { sendCheck() }
        case (.answering, Byte.same):
            finish(true)
        default:
            // U or N, any unknown byte, or any byte at the wrong moment.
            finish(false)
        }
    }

    private enum Deadline: Sendable { case launch, check, lifetime }

    /// Deadlines are never renewed. Strong capture: the lifetime cap ends this
    /// process even if the monitor itself is released without `stop`.
    private func arm(_ deadline: Deadline, _ delay: TimeInterval) {
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [self] in
            MainActor.assumeIsolated { self.expired(deadline) }
        }
    }

    private func expired(_ deadline: Deadline) {
        switch deadline {
        case .launch: if phase == .launching || phase == .awaitingReady { finish(false) }
        case .check: if phase == .verifying || phase == .answering { finish(false) }
        case .lifetime: finish(false)
        }
    }
}
