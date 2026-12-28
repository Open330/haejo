// Driver for tests/test_live_home_handoff.py. Compiled together with Swift
// that the test extracts verbatim from setup/LiveController.swift (LiveTarget,
// LiveFrontApp, LiveTargetIssue, LiveTargetPicker, LiveText.display) and
// setup/main.swift (LiveHandoffStep, liveHandoffStep, LiveHandoffFinish,
// liveHandoffFinish, liveHandoffTarget),
// wrapped in `enum Handoff`. Pure: synthetic CGWindowList rows and process
// facts only; no window, app activation, screen, Accessibility or process
// lookup. No global mutable state, so it builds in Swift 5 and Swift 6 modes.
import CoreGraphics
import Foundation

enum P {
    static let own: pid_t = 100
    static let notes: pid_t = 200        // regular app, canonical bundle
    static let agentTool: pid_t = 300    // accessory (not regular)
    static let hiddenApp: pid_t = 400    // hidden / gone: the lookup returns nil
    static let badBundle: pid_t = 500    // regular, bundle with a space
    static let other: pid_t = 600        // a second regular app
    static let big = CGRect(x: 40, y: 60, width: 900, height: 640)

    static func app(_ pid: pid_t) -> LiveFrontApp? {
        switch pid {
        case notes: return LiveFrontApp(pid: notes, bundle: "com.example.notes", name: "Notes\u{202E}\n  X", regular: true)
        case agentTool: return LiveFrontApp(pid: agentTool, bundle: "com.example.agent", name: "Agent", regular: false)
        case badBundle: return LiveFrontApp(pid: badBundle, bundle: "com.example bad", name: "Bad", regular: true)
        case other: return LiveFrontApp(pid: other, bundle: "com.example.other", name: "Other", regular: true)
        default: return nil
        }
    }

    static func row(_ pid: Double, id: Int?, _ rect: CGRect, layer: Int = 0, alpha: Double? = 1,
                    onscreen: Bool? = true, rawBounds: Any? = nil) -> [String: Any] {
        var r: [String: Any] = [kCGWindowOwnerPID as String: NSNumber(value: pid),
                                kCGWindowLayer as String: NSNumber(value: layer),
                                kCGWindowBounds as String: rawBounds ?? (rect.dictionaryRepresentation as NSDictionary)]
        if let id { r[kCGWindowNumber as String] = NSNumber(value: id) }
        if let alpha { r[kCGWindowAlpha as String] = NSNumber(value: alpha) }
        if let onscreen { r[kCGWindowIsOnscreen as String] = onscreen }
        return r
    }

    static var homeRow: [String: Any] { row(Double(own), id: 1, CGRect(x: 0, y: 0, width: 1060, height: 700)) }
}

typealias Pick = Result<LiveTarget, LiveTargetIssue>
typealias Finish = Handoff.LiveHandoffFinish
/// ended: a poll saw confirmed or abandoned; timedOut: the single tail look.
enum Outcome: Equatable { case ended(Int, Finish), timedOut(Finish), cancelled(Int) }

struct Runner {
    var failures: [String] = []

    mutating func check(_ ok: Bool, _ what: String) { if !ok { failures.append(what) } }

    func target(_ rows: [[String: Any]]) -> Pick { Handoff.liveHandoffTarget(ownPID: P.own, windows: rows, app: P.app) }
    func issue(_ r: Pick) -> LiveTargetIssue? { if case .failure(let i) = r { return i }; return nil }
    func value(_ r: Pick) -> LiveTarget? { if case .success(let t) = r { return t }; return nil }

    func same(_ id: CGWindowID, pid: pid_t = P.notes, bundle: String = "com.example.notes") -> Pick {
        .success(LiveTarget(bundle: bundle, pid: pid, windowID: id, frame: P.big, name: "n"))
    }

    func step(_ expected: LiveTarget, _ front: pid_t?, _ current: Pick) -> Handoff.LiveHandoffStep {
        Handoff.liveHandoffStep(expected: expected, frontPID: front, ownPID: P.own, current: current)
    }

    func finish(_ expected: LiveTarget, _ front: pid_t?, _ current: Pick, running: Bool = true) -> Finish {
        Handoff.liveHandoffFinish(expected: expected, frontPID: front, ownPID: P.own, current: current, running: running)
    }

    /// Mirror of startLiveFromHome's poll Task (the Python test pins the source):
    /// confirmed and abandoned both end through liveHandoffFinish with that
    /// poll's front and target; the timeout tail takes one more look (`tail`,
    /// default the last frame). `running` is the expected app's liveness.
    func poll(_ expected: LiveTarget, _ frames: [(pid_t?, Pick)], tail: (pid_t?, Pick)? = nil,
              running: Bool = true, cancelAt: Int? = nil) -> Outcome {
        for i in 0..<12 {
            if cancelAt == i { return .cancelled(i) }
            let f = i < frames.count ? frames[i] : frames[frames.count - 1]
            switch step(expected, f.0, f.1) {
            case .waiting: continue
            case .abandoned, .confirmed: return .ended(i + 1, finish(expected, f.0, f.1, running: running))
            }
        }
        if cancelAt == 12 { return .cancelled(12) }
        let last = tail ?? frames[frames.count - 1]
        return .timedOut(finish(expected, last.0, last.1, running: running))
    }

    mutating func run() {
        let home = P.homeRow, big = P.big
        let notes = Double(P.notes), other = Double(P.other), tool = Double(P.agentTool)

        // MARK: liveHandoffTarget

        // Eligible: the regular app's window right behind Haejo's home.
        let eligible = value(target([home, P.row(notes, id: 11, big), P.row(other, id: 21, big)]))
        check(eligible?.pid == P.notes && eligible?.windowID == 11 && eligible?.bundle == "com.example.notes"
              && eligible?.frame == big, "eligible window behind home")
        // Display name sanitised (bidi/newline), never the raw string.
        check(eligible?.name == "Notes X", "display name sanitised: \(eligible?.name ?? "nil")")

        // Own windows only, or nothing at all: no target, never Haejo itself.
        check(issue(target([home])) == .noWindow, "own window only")
        check(issue(target([home, P.row(Double(P.own), id: 2, big)])) == .noWindow, "several own windows only")
        check(issue(target([])) == .noWindow, "no windows")

        // Too small: the first eligible window is below LiveTargetPicker's minimum; fails closed, not skipped.
        check(issue(target([home, P.row(notes, id: 11, CGRect(x: 0, y: 0, width: 150, height: 600)),
                            P.row(other, id: 21, big)])) == .tooSmall, "too narrow fails closed")
        check(issue(target([home, P.row(notes, id: 11, CGRect(x: 0, y: 0, width: 600, height: 99))])) == .tooSmall,
              "too short fails closed")
        // Slivers (< 2 pt) and invisible / off-layer / off-screen rows are ignored.
        let skipped = value(target([home,
                                    P.row(tool, id: 31, CGRect(x: 0, y: 0, width: 1, height: 400)),
                                    P.row(tool, id: 32, big, layer: 25),
                                    P.row(tool, id: 33, big, alpha: 0),
                                    P.row(tool, id: 34, big, onscreen: false),
                                    P.row(notes, id: 11, big)]))
        check(skipped?.pid == P.notes && skipped?.windowID == 11, "slivers/overlays/transparent/offscreen skipped")

        // Hidden or vanished owner: fails closed, never falls through to the next app.
        check(issue(target([home, P.row(Double(P.hiddenApp), id: 41, big), P.row(notes, id: 11, big)])) == .noFrontApp,
              "hidden owner fails closed")
        // Unexpected process kinds: accessory, bad bundle, pid 0 / negative.
        check(issue(target([home, P.row(tool, id: 31, big), P.row(notes, id: 11, big)])) == .notRegular,
              "accessory owner fails closed")
        check(issue(target([home, P.row(Double(P.badBundle), id: 51, big)])) == .invalidBundle, "bad bundle fails closed")
        check(issue(target([home, P.row(0, id: 61, big), P.row(notes, id: 11, big)])) == .noFrontApp, "pid 0")
        check(issue(target([home, P.row(-5, id: 62, big), P.row(notes, id: 11, big)])) == .noFrontApp, "negative pid")
        // Geometry the picker cannot trust: missing number, absurd coordinates, unreadable bounds.
        check(issue(target([home, P.row(notes, id: nil, big)])) == .invalidGeometry, "missing window number")
        check(issue(target([home, P.row(notes, id: 11, CGRect(x: 200_000, y: 0, width: 900, height: 600))]))
              == .invalidGeometry, "absurd coordinates")
        check(issue(target([home, P.row(notes, id: 11, big, rawBounds: "not a dict")])) == .noWindow,
              "unreadable bounds skipped")
        // Two windows of the same app: always the topmost one, never the one behind.
        let topmost = value(target([home, P.row(notes, id: 12, big), P.row(notes, id: 11, big)]))
        check(topmost?.windowID == 12, "topmost window of the app chosen")

        // MARK: liveHandoffStep

        guard let expected = eligible else { failures.append("no expected target"); return }
        check(step(expected, nil, same(11)) == .waiting, "no front app waits")
        check(step(expected, P.own, same(11)) == .waiting, "Haejo still front waits")
        check(step(expected, P.own, .failure(.ownApp)) == .waiting, "Haejo front, own-app issue waits")
        check(step(expected, P.notes, same(11)) == .confirmed, "exact window confirmed")
        check(step(expected, P.notes, same(12)) == .waiting, "same app, other window: never confirmed")
        check(step(expected, P.notes, same(11, bundle: "com.example.other")) == .waiting,
              "same id other bundle: never confirmed")
        check(step(expected, P.notes, same(11, pid: P.other)) == .waiting, "same id other pid: never confirmed")
        for bad in [LiveTargetIssue.covered, .tooSmall, .noWindow, .notRegular, .invalidGeometry, .noFrontApp] {
            check(step(expected, P.notes, .failure(bad)) == .waiting, "expected app settling (\(bad)) waits")
        }
        check(step(expected, P.other, same(11)) == .abandoned, "another app front abandons even if the target reads equal")
        check(step(expected, P.agentTool, .failure(.notRegular)) == .abandoned, "accessory front abandons")

        // MARK: liveHandoffFinish

        // Only the exact expected window of the running expected app pins.
        check(finish(expected, P.notes, same(11)) == .pin, "exact window pins")
        check(finish(expected, P.notes, same(12)) == .prompt(.changed, restoreHome: false),
              "same pid, other window id: prompt, never a pin")
        check(finish(expected, P.notes, same(11, bundle: "com.example.other")) == .prompt(.changed, restoreHome: false),
              "same pid and id, other bundle: prompt")
        check(finish(expected, P.notes, same(11, pid: P.other)) == .prompt(.changed, restoreHome: false),
              "same id, other pid in the target: prompt")
        for bad in [LiveTargetIssue.covered, .tooSmall, .noWindow, .notRegular, .invalidGeometry, .noFrontApp] {
            check(finish(expected, P.notes, .failure(bad)) == .prompt(.changed, restoreHome: false),
                  "expected app front without a readable window (\(bad)): prompt")
        }
        // Haejo still in front: its home returns under the prompt.
        check(finish(expected, P.own, .failure(.ownApp)) == .prompt(.noWindow, restoreHome: true), "Haejo front restores")
        check(finish(expected, P.own, same(11)) == .prompt(.noWindow, restoreHome: true),
              "Haejo front never pins even if the target reads equal")
        check(finish(expected, nil, same(11)) == .prompt(.noWindow, restoreHome: false), "nothing in front: prompt")
        // Another app the person chose: nothing at all.
        check(finish(expected, P.other, same(11)) == Finish.none, "another app front: nothing, even if the target reads equal")
        check(finish(expected, P.agentTool, .failure(.notRegular)) == Finish.none, "accessory front: nothing")
        // The expected app quit (or its pid now belongs to another bundle): prompt, never a pin.
        check(finish(expected, P.notes, same(11), running: false) == .prompt(.gone, restoreHome: false),
              "quit or reused pid with an equal-looking target: prompt, no pin")
        check(finish(expected, P.other, same(21, pid: P.other), running: false) == .prompt(.gone, restoreHome: false),
              "quit while another app is front: prompt")
        check(finish(expected, nil, .failure(.noFrontApp), running: false) == .prompt(.gone, restoreHome: false),
              "quit with nothing front: prompt")
        check(finish(expected, P.own, .failure(.ownApp), running: false) == .prompt(.gone, restoreHome: true),
              "quit with Haejo front: home returns under the prompt")

        // MARK: poll loop

        let settling: (pid_t?, Pick) = (P.own, .failure(.ownApp))
        let elsewhere: (pid_t?, Pick) = (P.other, same(21, pid: P.other, bundle: "com.example.other"))
        check(poll(expected, [settling, settling, (P.notes, same(11))]) == .ended(3, .pin), "confirmed after settling")
        check(poll(expected, [settling, elsewhere]) == .ended(2, Finish.none),
              "abandon to another running app is terminal and silent")
        check(poll(expected, [settling, elsewhere], running: false) == .ended(2, .prompt(.gone, restoreHome: false)),
              "expected app quit: prompt without a pin")
        check(poll(expected, [(P.notes, same(12)), elsewhere]) == .ended(2, Finish.none),
              "wrong window, then the person moves on: nothing")
        check(poll(expected, [settling]) == .timedOut(.prompt(.noWindow, restoreHome: true)),
              "timeout with Haejo front restores home under the prompt")
        let late: [(pid_t?, Pick)] = Array(repeating: settling, count: 12) + [(P.notes, same(11))]
        check(poll(expected, late, tail: settling) == .timedOut(.prompt(.noWindow, restoreHome: true)),
              "a confirmation after the 12th poll is not seen when Haejo is front at the tail")
        check(poll(expected, [settling], tail: (P.notes, same(11))) == .timedOut(.pin),
              "the tail's own look pins only the exact window")
        check(poll(expected, [(P.notes, same(12))]) == .timedOut(.prompt(.changed, restoreHome: false)),
              "wrong window of same app never confirms and never pins")
        check(poll(expected, [(P.notes, same(12))], tail: (P.notes, same(13)))
              == .timedOut(.prompt(.changed, restoreHome: false)), "same pid, yet another window id at the tail: no pin")
        check(poll(expected, [(nil, .failure(.noFrontApp))], running: false)
              == .timedOut(.prompt(.gone, restoreHome: false)), "quit during the wait: prompt without a pin")
        check(poll(expected, [(P.notes, same(11))], running: false) == .ended(1, .prompt(.gone, restoreHome: false)),
              "reused pid confirming an equal-looking window: prompt, no pin")
        check(poll(expected, [settling], cancelAt: 4) == .cancelled(4), "cancel stops polling")
    }
}

var runner = Runner()
runner.run()
if runner.failures.isEmpty { print("live-home-handoff-pass") } else {
    for f in runner.failures { print("FAIL: \(f)") }
    exit(1)
}
