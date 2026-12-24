// Headless checks for the numbered marks in setup/LiveOverlay.swift. Pure
// decisions only: synthetic window lists and displays, no panels, no window
// server, no screens are read.
import AppKit

nonisolated(unsafe) var failures = 0  // single-threaded fixture
func check(_ condition: @autoclosure () -> Bool, _ message: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(message)") }
}

let main = LiveOverlayScreen(frame: CGRect(x: 0, y: 0, width: 1512, height: 982), scale: 2)
let left = LiveOverlayScreen(frame: CGRect(x: -1920, y: -300, width: 1920, height: 1080), scale: 1)
let windowFrame = CGRect(x: 100, y: 100, width: 800, height: 600)
func record(_ number: CGWindowID, pid: pid_t = 42, bounds: CGRect, layer: Int = 0, alpha: Double = 1,
            onscreen: Bool = true) -> LiveOverlayWindowRecord {
    LiveOverlayWindowRecord(number: number, pid: pid, layer: layer, alpha: alpha, bounds: bounds, isOnscreen: onscreen)
}
func env(_ windows: [LiveOverlayWindowRecord], screens: [LiveOverlayScreen] = [main, left],
         front: pid_t? = 42, own: Set<CGWindowID> = [99]) -> LiveOverlayEnvironment {
    LiveOverlayEnvironment(windows: windows, screens: screens, frontmostPID: front, ownWindowNumbers: own)
}
let base = record(7, bounds: windowFrame)
let steady = env([base])

/// A 4 x 3 grid of 96 x 28 buttons, 40 pt apart: badges never touch.
func grid(_ numbers: [Int] = Array(1...12)) -> [[Int]] {
    numbers.map { n in
        let i = n - 1
        return [n, 140 + (i % 4) * 160, 160 + (i / 4) * 80, 96, 28]
    }
}
func request(_ rows: [[Int]] = grid(), id: CGWindowID = 7, pid: pid_t = 42,
             window: CGRect = windowFrame) -> LiveOverlayMarksRequest? {
    LiveOverlayMarksRequest(windowID: id, pid: pid, windowFrame: window, marks: rows)
}
func shown(_ d: LiveOverlayMarksDecision) -> [LiveOverlayBadge] {
    if case .show(let b, _) = d { return b }
    return []
}
func leftOut(_ d: LiveOverlayMarksDecision) -> [Int: LiveOverlayRejection] {
    if case .show(_, let l) = d { return l }
    return [:]
}
func rejection(_ d: LiveOverlayMarksDecision) -> LiveOverlayRejection? {
    if case .reject(let r) = d { return r }
    return nil
}

// 1. The wire rows are taken whole or not at all.
check(request() != nil && request()!.marks.count == 12, "12 grid marks parse")
check(request([[1, 140, 160, 96, 28], [3, 300, 160, 96, 28], [4, 460, 160, 96, 28]])?.marks.map(\.number) == [1, 3, 4],
      "gaps kept")
let badRows: [(String, [[Int]])] = [
    ("no rows", []),
    ("13 rows", (1...13).map { [$0, 110 + ($0 % 6) * 100, 120 + ($0 / 6) * 60, 40, 20] }),
    ("four values", [[1, 140, 160, 96]]),
    ("six values", [[1, 140, 160, 96, 28, 0]]),
    ("number 0", [[0, 140, 160, 96, 28]]),
    ("number 13", [[13, 140, 160, 96, 28]]),
    ("negative number", [[-1, 140, 160, 96, 28]]),
    ("not increasing", [[2, 140, 160, 96, 28], [1, 300, 160, 96, 28]]),
    ("repeated number", [[2, 140, 160, 96, 28], [2, 300, 160, 96, 28]]),
    ("narrow", [[1, 140, 160, 3, 28]]),
    ("flat", [[1, 140, 160, 96, 3]]),
    ("zero size", [[1, 140, 160, 0, 0]]),
    ("negative size", [[1, 140, 160, -96, 28]]),
    ("outside window", [[1, 850, 160, 96, 28]]),
    ("sticks out of window", [[1, 90, 160, 96, 28]]),
    ("huge", [[1, 100_000, 160, 96, 28]]),
    ("overflowing", [[1, Int.max, 160, 96, 28]]),
    ("most negative", [[1, Int.min, 160, 96, 28]]),
    ("most negative size", [[1, 140, 160, Int.min, 28]]),
    ("overlapping targets", [[1, 140, 160, 96, 28], [2, 200, 170, 96, 28]]),
]
for (name, rows) in badRows { check(request(rows) == nil, "refused: \(name)") }
check(request([[1, 140, 160, 96, 28], [2, 236, 160, 96, 28]]) != nil, "touching edges are not overlapping")
check(request(id: 0) == nil && request(pid: 0) == nil, "window 0 / pid 0")
check(request(window: CGRect(x: CGFloat.nan, y: 0, width: 10, height: 10)) == nil, "bad window frame")

// 2. Happy path: all twelve, numbers as asked, one 24 pt panel each on the corner.
let all = LiveOverlayMarksPolicy.evaluate(request()!, in: steady)
let badges = shown(all)
check(badges.map(\.number) == Array(1...12) && leftOut(all).isEmpty, "all twelve \(all)")
for (badge, row) in zip(badges, grid()) {
    let f = badge.panelFrame
    check(f.width == LiveOverlayBadge.side && f.height == LiveOverlayBadge.side && f == f.integral, "whole-point 24 pt panel \(f)")
    check(windowFrame.contains(f) && main.frame.contains(f), "inside the window and one display \(f)")
    check(abs(badge.disc.midX - CGFloat(row[1])) <= 0.5 && abs(badge.disc.midY - CGFloat(row[2])) <= 0.5,
          "centred on the target's top-left corner \(badge.disc) \(row)")
}
check(badges.allSatisfy { a in badges.allSatisfy { b in a == b || !a.disc.intersects(b.disc) } }, "no two discs touch")

// 3. Gaps are kept, never renumbered.
check(shown(LiveOverlayMarksPolicy.evaluate(request(grid([1, 3, 4, 9, 12]))!, in: steady)).map(\.number) == [1, 3, 4, 9, 12],
      "gaps preserved")

// 4. Collisions: a lower number keeps its place, the higher one is left out.
let tight = [[1, 140, 160, 96, 12], [2, 140, 174, 96, 12], [3, 140, 300, 96, 28]]
let tightDecision = LiveOverlayMarksPolicy.evaluate(request(tight)!, in: steady)
check(shown(tightDecision).map(\.number) == [1, 3] && leftOut(tightDecision) == [2: .overlapping],
      "colliding badge left out, numbers unchanged \(tightDecision)")

// 5. Covering windows, per badge. The Haejo Live panel is another window of
// our process and counts; only the overlay's own panels are skipped.
let haejoPanel = record(31, pid: 9, bounds: CGRect(x: 440, y: 230, width: 460, height: 270), layer: 3)
let covered = LiveOverlayMarksPolicy.evaluate(request()!, in: env([haejoPanel, base]))
check(Set(leftOut(covered).keys) == [7, 8, 11, 12] && leftOut(covered).values.allSatisfy { $0 == .occluded },
      "badges under the Haejo panel left out \(leftOut(covered))")
check(shown(covered).map(\.number) == [1, 2, 3, 4, 5, 6, 9, 10], "the rest stay \(shown(covered).map(\.number))")
check(shown(covered).allSatisfy { !$0.panelFrame.intersects(haejoPanel.bounds) }, "no badge paints over the panel")
let ownPanel = record(99, pid: 9, bounds: CGRect(x: 100, y: 100, width: 800, height: 600), layer: 3)
check(shown(LiveOverlayMarksPolicy.evaluate(request()!, in: env([ownPanel, base]))).count == 12, "own panels skipped")
check(shown(LiveOverlayMarksPolicy.evaluate(request()!, in: env([ownPanel, base], own: []))).isEmpty,
      "an unknown window with our old number is not skipped")
check(shown(LiveOverlayMarksPolicy.evaluate(request()!, in: env([record(12, pid: 50, bounds: windowFrame, alpha: 0), base]))).count == 12,
      "transparent window ignored")
check(shown(LiveOverlayMarksPolicy.evaluate(request()!, in: env([base, record(13, pid: 50, bounds: windowFrame)]))).count == 12,
      "window behind ignored")
let malformed = LiveOverlayWindowRecord.records(from: [[kCGWindowNumber as String: NSNumber(value: 14)]])
check(rejection(LiveOverlayMarksPolicy.evaluate(request()!, in: env(malformed + [base]))) == .occluded,
      "malformed row in front covers all")

// 6. Window-wide conditions refuse everything.
let whole: [(String, LiveOverlayEnvironment, LiveOverlayRejection)] = [
    ("missing", env([]), .windowMissing),
    ("pid reuse", env([record(7, pid: 43, bounds: windowFrame)]), .ownerMismatch),
    ("hidden", env([record(7, bounds: windowFrame, onscreen: false)]), .windowNotVisible),
    ("high layer", env([record(7, bounds: windowFrame, layer: 8)]), .windowNotVisible),
    ("moved", env([record(7, bounds: windowFrame.offsetBy(dx: 4, dy: 0))]), .windowMoved),
    ("other app front", env([base], front: 50), .notFrontmost),
    ("no front app", env([base], front: nil), .notFrontmost),
    ("no displays", env([base], screens: []), .offscreen),
]
for (name, environment, reason) in whole {
    check(rejection(LiveOverlayMarksPolicy.evaluate(request()!, in: environment)) == reason, "\(name) refuses all")
}
check(!shown(LiveOverlayMarksPolicy.evaluate(request()!, in: env([record(7, bounds: windowFrame.offsetBy(dx: 0.5, dy: 0))]))).isEmpty,
      "rounding tolerance")

// 7. Window edges, small windows and displays.
let corner = shown(LiveOverlayMarksPolicy.evaluate(request([[1, 100, 100, 40, 20], [2, 860, 676, 40, 24]])!, in: steady))
check(corner.count == 2 && corner.allSatisfy { windowFrame.contains($0.panelFrame) }, "pushed inside at the corners \(corner)")
let smallWindow = CGRect(x: 100, y: 100, width: 20, height: 300)
check(rejection(LiveOverlayMarksPolicy.evaluate(request([[1, 104, 120, 10, 10]], window: smallWindow)!,
                                                in: env([record(7, bounds: smallWindow)]))) == .tooSmall,
      "no room for a badge")
let span = CGRect(x: -400, y: 100, width: 800, height: 400)
let spanMarks = [[1, -300, 200, 80, 24], [2, -30, 300, 80, 24], [3, 100, 200, 80, 24]]
let spanBadges = shown(LiveOverlayMarksPolicy.evaluate(request(spanMarks, window: span)!, in: env([record(7, bounds: span)])))
check(spanBadges.count == 3, "spanning window \(spanBadges)")
check(spanBadges.allSatisfy { b in [main, left].contains { $0.frame.contains(b.panelFrame) } }, "each badge on one display")
check(spanBadges.first { $0.number == 2 }.map { main.frame.contains($0.panelFrame) } == true,
      "badge on the display holding most of its target")

// 8. Model: one of ring or marks, fixed 5 s, latest wins, clear() ends all.
var m = LiveOverlayModel()
let ringRequest = LiveOverlayRequest(windowID: 7, pid: 42, windowFrame: windowFrame,
                                     targetFrame: CGRect(x: 200, y: 200, width: 120, height: 30), number: 3)
_ = m.show(ringRequest, in: steady, highContrast: false, now: 0, live: false)
check(m.shown != nil && m.marks == nil, "ring up")
var drawn = m.showMarks(windowID: 7, pid: 42, windowFrame: windowFrame, marks: grid(), in: steady,
                        highContrast: false, now: 1)
check(drawn == Array(1...12) && m.shown == nil && m.marks?.badges.count == 12, "marks replace the ring")
check(m.marks?.lifetime.deadline == 1 + LiveOverlayLifetime.marksDuration && m.lastRejection == nil, "5 s deadline")
check(m.tick(now: 5.95) != .expire && m.tick(now: 6.0) == .expire, "expires at 5 s")
check(LiveOverlayLifetime(generation: 1, shownAt: 0, duration: 60, cap: 60).deadline == LiveOverlayLifetime.marksDuration,
      "never above 5 s")
check(LiveOverlayLifetime(generation: 1, shownAt: 0, duration: 60).deadline == LiveOverlayLifetime.maximumDuration,
      "ring still 3 s")
let generation = m.generation
drawn = m.showMarks(windowID: 7, pid: 42, windowFrame: windowFrame, marks: grid([2, 5]), in: steady,
                    highContrast: true, now: 2)
check(drawn == [2, 5] && m.marks?.badges.map(\.number) == [2, 5] && m.generation == generation + 1,
      "a new answer replaces the old marks, nothing stacks")
check(m.marks?.lifetime.deadline == 2 + LiveOverlayLifetime.marksDuration, "own fresh deadline")
_ = m.show(ringRequest, in: steady, highContrast: false, now: 3, live: false)
check(m.marks == nil && m.shown != nil, "a ring replaces the marks")
drawn = m.showMarks(windowID: 7, pid: 42, windowFrame: windowFrame, marks: grid(), in: steady, highContrast: false, now: 3)
m.end(.cleared)
check(m.marks == nil && m.shown == nil && m.lastRejection == .cleared && m.tick(now: 3.1) == .stale, "clear ends all")
drawn = m.showMarks(windowID: 7, pid: 42, windowFrame: windowFrame, marks: [[1, 0, 0, 1, 1]], in: steady,
                    highContrast: false, now: 4)
check(drawn.isEmpty && m.marks == nil && m.lastRejection == .invalidRequest, "malformed refuses")
_ = m.show(ringRequest, in: steady, highContrast: false, now: 4, live: false)
drawn = m.showMarks(windowID: 7, pid: 42, windowFrame: windowFrame, marks: grid(), in: env([base], front: 50),
                    highContrast: false, now: 4)
check(drawn.isEmpty && m.marks == nil && m.shown == nil && m.lastRejection == .notFrontmost,
      "a refused answer still takes the old ring down")

// 9. Revalidation from one snapshot per pass.
func fresh(_ rows: [[Int]] = grid(), _ environment: LiveOverlayEnvironment = steady) -> LiveOverlayModel {
    var model = LiveOverlayModel()
    _ = model.showMarks(windowID: 7, pid: 42, windowFrame: windowFrame, marks: rows, in: environment,
                        highContrast: false, now: 0)
    return model
}
m = fresh()
check(m.revalidate(in: steady) == .keep && m.marks?.badges.count == 12, "unchanged keeps")
let partly = record(32, pid: 50, bounds: CGRect(x: 120, y: 140, width: 60, height: 40))
check(m.revalidate(in: env([partly, base])) == .hide([1]) && m.marks?.badges.map(\.number) == Array(2...12),
      "newly covered badge hidden alone")
check(m.revalidate(in: steady) == .keep && m.marks?.badges.count == 11, "uncovered again: not brought back")
for (name, environment, reason) in whole {
    var model = fresh()
    // Losing every display is first of all a display change.
    let expected: LiveOverlayRejection = environment.screens.isEmpty ? .screenChanged : reason
    check(model.revalidate(in: environment) == .end(expected) && model.marks?.badges.count == 12,
          "\(name) while shown ends all")
}
var screensChanged = fresh()
check(screensChanged.revalidate(in: env([base], screens: [main])) == .end(.screenChanged), "display change ends all")
var everything = fresh()
check(everything.revalidate(in: env([record(33, pid: 50, bounds: windowFrame), base])) == .end(.occluded),
      "all covered ends")
// A badge left out at first never pushes a shown one out later.
let shadow = record(34, pid: 50, bounds: CGRect(x: 120, y: 140, width: 36, height: 20))
var late = fresh(tight, env([shadow, base]))
check(late.marks?.badges.map(\.number) == [2, 3], "1 covered, 2 drawn in its stead")
check(late.revalidate(in: steady) == .keep && late.marks?.badges.map(\.number) == [2, 3],
      "1 uncovered later: 2 stays, 1 stays out")
var stale = fresh()
_ = stale.revalidate(in: env([partly, base]))
check(stale.tick(now: 0.5) != .stale, "a pass never changes the generation")
print("live-marks shown=12 gaps=1,3,4,9,12 haejo-panel-left=7,8,11,12 duration=\(LiveOverlayLifetime.marksDuration)")

// 10. macOS 27 Dock passive backdrop: the same narrow exception as the ring,
// judged per badge, only inside the display's work area, rebuilt each pass.
let dockPID: pid_t = 77
let mainArea = LiveOverlayWorkArea(frame: main.frame, visible: CGRect(x: 0, y: 33, width: 1512, height: 880))
let leftArea = LiveOverlayWorkArea(frame: left.frame, visible: CGRect(x: -1920, y: -275, width: 1920, height: 1055))
let dockApp = LiveOverlayDockApp(pid: dockPID, bundlePath: "/System/Library/CoreServices/Dock.app",
                                 executablePath: "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock",
                                 isTerminated: false, isActive: false)
let dockBackdrop = LiveOverlayPassiveBackdrop.verified(systemMajorVersion: 27, processes: [dockApp], frontmostPID: 42,
                                                       workAreas: [mainArea, leftArea])
let dockRow = record(500, pid: dockPID, bounds: main.frame, layer: 20)
func denv(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop? = dockBackdrop,
          front: pid_t? = 42) -> LiveOverlayEnvironment {
    var e = env(windows, front: front)
    e.passiveBackdrop = backdrop
    return e
}
check(dockBackdrop != nil, "backdrop verified")
check(LiveOverlayPassiveBackdrop.verified(systemMajorVersion: 26, processes: [dockApp], frontmostPID: 42,
                                          workAreas: [mainArea]) == nil, "macOS 26 refused")
// Positive: all twelve, placed exactly as with no Dock row.
let withDock = LiveOverlayMarksPolicy.evaluate(request()!, in: denv([dockRow, base]))
check(withDock == all, "passive Dock row passed over for every badge \(withDock)")
// As before without a verified backdrop: every badge is covered.
check(rejection(LiveOverlayMarksPolicy.evaluate(request()!, in: env([dockRow, base]))) == .occluded, "no backdrop: refused as before")
// Real obstacles still leave their badges out, with the Dock row present.
let coveredWithDock = LiveOverlayMarksPolicy.evaluate(request()!, in: denv([haejoPanel, dockRow, base]))
check(coveredWithDock == covered, "Haejo panel still leaves 7, 8, 11, 12 out \(leftOut(coveredWithDock))")
check(LiveOverlayMarksPolicy.evaluate(request()!, in: denv([dockRow, haejoPanel, base])) == covered, "obstacle behind the Dock row too")
// Not the exempt shape: every badge covered.
var shifted = dockRow; shifted.bounds = main.frame.offsetBy(dx: 1, dy: 0)
var partial = dockRow; partial.bounds.size.height = 900
var faint = dockRow; faint.alpha = 0.99
var raised = dockRow; raised.layer = 21
var incomplete = dockRow; incomplete.complete = false
// The visible Dock bar in the strip below the work area: disjoint from every badge.
let dockBar = record(501, pid: dockPID, bounds: CGRect(x: 300, y: 913, width: 900, height: 69), layer: 20)
check(LiveOverlayMarksPolicy.evaluate(request()!, in: denv([dockRow, dockBar, base])) == all, "a disjoint Dock bar blocks no badge")
check(LiveOverlayMarksPolicy.evaluate(request()!, in: denv([dockBar, dockRow, base])) == all, "nor in front of the row")
// A second Dock row over the window, and a duplicate full row: both still cover.
let second = record(505, pid: dockPID, bounds: windowFrame, layer: 20)
let duplicate = record(506, pid: dockPID, bounds: main.frame, layer: 20)
let stranger = record(502, pid: 78, bounds: main.frame, layer: 20)
let notExempt: [(String, LiveOverlayEnvironment)] = [
    ("shifted", denv([shifted, base])), ("partial", denv([partial, base])), ("alpha", denv([faint, base])),
    ("layer 21", denv([raised, base])), ("incomplete", denv([incomplete, base])),
    ("two Dock rows", denv([dockRow, second, base])), ("second Dock row in front", denv([second, dockRow, base])),
    ("duplicate full Dock row", denv([dockRow, duplicate, base])),
    ("duplicate full Dock row with the bar", denv([dockBar, duplicate, dockRow, base])),
    ("unknown owner", denv([stranger, base])),
    ("spanning", denv([record(503, pid: dockPID, bounds: main.frame.union(left.frame), layer: 20), base])),
    ("no backdrop", denv([dockRow, base], backdrop: nil)),
    ("backdrop for the target app", denv([record(504, pid: 42, bounds: main.frame, layer: 20), base],
                                         backdrop: LiveOverlayPassiveBackdrop(pid: 42, workAreas: [mainArea]))),
]
for (name, environment) in notExempt {
    check(rejection(LiveOverlayMarksPolicy.evaluate(request()!, in: environment)) == .occluded, "still covers all: \(name)")
}
check(rejection(LiveOverlayMarksPolicy.evaluate(request()!, in: denv([dockRow, base], front: 50))) == .notFrontmost,
      "front app still required")
// Per badge, only inside the work area: a badge reaching the menu bar is left out.
let highWindow = CGRect(x: 100, y: 25, width: 800, height: 600)
let highMarks = [[1, 140, 30, 96, 28], [2, 140, 200, 96, 28]]
let highNoDock = LiveOverlayMarksPolicy.evaluate(request(highMarks, window: highWindow)!, in: env([record(7, bounds: highWindow)]))
check(shown(highNoDock).map(\.number) == [1, 2], "both shown with no Dock row \(highNoDock)")
let highDock = LiveOverlayMarksPolicy.evaluate(request(highMarks, window: highWindow)!,
                                               in: denv([dockRow, record(7, bounds: highWindow)]))
check(shown(highDock).map(\.number) == [2] && leftOut(highDock) == [1: .occluded], "menu-bar badge left out \(highDock)")
// Revalidation: rebuilt each pass; a new obstacle or a changed Dock row ends or hides.
var dm = fresh(grid(), denv([dockRow, base]))
check(dm.marks?.badges.count == 12, "marks up past the Dock row")
check(dm.revalidate(in: denv([dockRow, base])) == .keep, "unchanged keeps")
check(dm.revalidate(in: denv([partly, dockRow, base])) == .hide([1]), "new obstacle hides its badge")
check(dm.revalidate(in: denv([dockRow, partly, base])) == .keep && dm.marks?.badges.count == 11, "stays hidden")
dm = fresh(grid(), denv([dockRow, base]))
check(dm.revalidate(in: denv([shifted, base])) == .end(.occluded), "Dock row shifts: all end")
dm = fresh(grid(), denv([dockRow, base]))
check(dm.revalidate(in: denv([dockRow, base], backdrop: nil)) == .end(.occluded), "Dock no longer verified: all end")
dm = fresh(grid(), denv([dockRow, base]))
check(dm.revalidate(in: denv([dockRow, second, base])) == .end(.occluded), "second Dock row: all end")
dm = fresh(grid(), denv([dockRow, base]))
check(dm.revalidate(in: denv([dockRow, duplicate, base])) == .end(.occluded), "duplicate full Dock row: all end")
dm = fresh(grid(), denv([dockRow, base]))
check(dm.revalidate(in: denv([dockBar, dockRow, base])) == .keep, "disjoint Dock bar appearing keeps")
dm = fresh(grid(), denv([dockRow, base]))
check(dm.revalidate(in: denv([stranger, base])) == .end(.occluded), "unknown owner: all end")
print("live-marks-dock shown=12 not-exempt=\(notExempt.count) menu-bar-left=1")

// 11. Two 2560 x 1440 displays stacked (second at Quartz y = 1440); the
// bottom one holds the Dock, so its work area starts at its frame's top and
// is 46 pt shorter. One passive row per display, the Dock bar in the strip.
let top = LiveOverlayScreen(frame: CGRect(x: 0, y: 0, width: 2560, height: 1440), scale: 2)
let bottom = LiveOverlayScreen(frame: CGRect(x: 0, y: 1440, width: 2560, height: 1440), scale: 2)
let topArea = LiveOverlayWorkArea(frame: top.frame, visible: CGRect(x: 0, y: 25, width: 2560, height: 1415))
let bottomArea = LiveOverlayWorkArea(frame: bottom.frame, visible: CGRect(x: 0, y: 1440, width: 2560, height: 1394))
let stacked = LiveOverlayPassiveBackdrop.verified(systemMajorVersion: 27, processes: [dockApp], frontmostPID: 42,
                                                  workAreas: [topArea, bottomArea])
check(stacked != nil, "stacked backdrop verified")
let topRow = record(600, pid: dockPID, bounds: top.frame, layer: 20)
let bottomRow = record(601, pid: dockPID, bounds: bottom.frame, layer: 20)
let bottomBar = record(602, pid: dockPID, bounds: CGRect(x: 700, y: 2834, width: 1160, height: 46), layer: 20)
let dual = [topRow, bottomRow, bottomBar]
func senv(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop? = stacked,
          screens: [LiveOverlayScreen] = [top, bottom]) -> LiveOverlayEnvironment {
    var e = env(windows, screens: screens)
    e.passiveBackdrop = backdrop
    return e
}
// A window on the bottom display, its grid shifted down by 1500 pt.
let lowWindow = CGRect(x: 100, y: 1600, width: 800, height: 600)
let lowGrid = grid().map { [$0[0], $0[1], $0[2] + 1500, $0[3], $0[4]] }
let lowBase = record(7, bounds: lowWindow)
let lowPlain = LiveOverlayMarksPolicy.evaluate(request(lowGrid, window: lowWindow)!, in: env([lowBase], screens: [top, bottom]))
check(shown(lowPlain).count == 12, "bottom display: twelve with no Dock rows \(lowPlain)")
let dualShown: [(String, LiveOverlayMarksDecision, LiveOverlayMarksDecision)] = [
    ("bottom display", LiveOverlayMarksPolicy.evaluate(request(lowGrid, window: lowWindow)!, in: senv(dual + [lowBase])), lowPlain),
    ("bottom display, bar first", LiveOverlayMarksPolicy.evaluate(request(lowGrid, window: lowWindow)!,
                                                                  in: senv([bottomBar, bottomRow, topRow, lowBase])), lowPlain),
    ("top display", LiveOverlayMarksPolicy.evaluate(request()!, in: senv(dual + [base])),
     LiveOverlayMarksPolicy.evaluate(request()!, in: env([base], screens: [top, bottom]))),
    ("top display beside a duplicate bottom row",
     LiveOverlayMarksPolicy.evaluate(request()!, in: senv(dual + [record(603, pid: dockPID, bounds: bottom.frame, layer: 20), base])),
     LiveOverlayMarksPolicy.evaluate(request()!, in: env([base], screens: [top, bottom]))),
]
for (name, decision, expected) in dualShown {
    check(shown(decision).count == 12 && decision == expected, "stacked marks show: \(name) \(decision)")
}
func lowMarks(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop? = stacked,
              screens: [LiveOverlayScreen] = [top, bottom]) -> LiveOverlayMarksDecision {
    LiveOverlayMarksPolicy.evaluate(request(lowGrid, window: lowWindow)!,
                                    in: senv(windows + [lowBase], backdrop: backdrop, screens: screens))
}
let dualRefused: [(String, LiveOverlayMarksDecision)] = [
    ("no backdrop", lowMarks(dual, backdrop: nil)),
    ("Dock bar over the window", lowMarks([topRow, bottomRow, record(602, pid: dockPID, bounds: lowWindow, layer: 20)])),
    ("duplicate bottom row", lowMarks(dual + [record(603, pid: dockPID, bounds: bottom.frame, layer: 20)])),
    ("bottom row shifted", lowMarks([topRow, record(601, pid: dockPID, bounds: bottom.frame.offsetBy(dx: 0, dy: 1), layer: 20), bottomBar])),
    ("bottom row in the work area's shape", lowMarks([topRow, record(601, pid: dockPID, bounds: bottomArea.visible, layer: 20), bottomBar])),
    ("bottom row spans both displays", lowMarks([record(601, pid: dockPID, bounds: top.frame.union(bottom.frame), layer: 20), bottomBar])),
    ("unknown owner, bottom shape", lowMarks(dual + [record(604, pid: 78, bounds: bottom.frame, layer: 20)])),
    ("Dock row on another layer", lowMarks(dual + [record(605, pid: dockPID, bounds: bottom.frame, layer: 21)])),
    ("bottom work area missing", lowMarks(dual, backdrop: LiveOverlayPassiveBackdrop.verified(systemMajorVersion: 27,
        processes: [dockApp], frontmostPID: 42, workAreas: [topArea]))),
    ("displays overlap", lowMarks(dual, screens: [top, LiveOverlayScreen(frame: bottom.frame.offsetBy(dx: 0, dy: -1), scale: 2)])),
    ("bottom display listed twice", lowMarks(dual, screens: [top, bottom, bottom])),
]
for (name, decision) in dualRefused {
    check(rejection(decision) == .occluded, "stacked marks still covered: \(name) \(decision)")
}
// Per badge: one reaching the bottom Dock strip, and one cropped at the
// shared display edge, are left out; the others stay.
let edgeWindow = CGRect(x: 100, y: 1300, width: 800, height: 1580)
// 1 sits mostly on the bottom display, so its badge is pushed to y = 1440.
let edgeMarks = [[1, 140, 1430, 96, 28], [2, 140, 1700, 96, 28], [3, 140, 2850, 96, 28]]
let edgePlain = LiveOverlayMarksPolicy.evaluate(request(edgeMarks, window: edgeWindow)!,
                                                in: env([record(7, bounds: edgeWindow)], screens: [top, bottom]))
check(shown(edgePlain).map(\.number) == [1, 2, 3], "all three shown with no Dock rows \(edgePlain)")
let edgeDock = LiveOverlayMarksPolicy.evaluate(request(edgeMarks, window: edgeWindow)!,
                                               in: senv(dual + [record(7, bounds: edgeWindow)]))
check(shown(edgeDock).map(\.number) == [2] && leftOut(edgeDock) == [1: .occluded, 3: .occluded],
      "shared-edge and Dock-strip badges left out \(edgeDock)")
var sdm = LiveOverlayModel()
_ = sdm.showMarks(windowID: 7, pid: 42, windowFrame: lowWindow, marks: lowGrid, in: senv(dual + [lowBase]),
                  highContrast: false, now: 0)
check(sdm.marks?.badges.count == 12, "bottom marks up past both rows and the bar")
check(sdm.revalidate(in: senv([bottomBar, topRow, bottomRow, lowBase])) == .keep, "reordered rows keep")
check(sdm.revalidate(in: senv(dual + [record(603, pid: dockPID, bounds: bottom.frame, layer: 20), lowBase])) == .end(.occluded),
      "a duplicate bottom row ends all")
print("live-marks-dual shown=\(dualShown.count) refused=\(dualRefused.count) edge-left=1,3")

if failures == 0 { print("live-marks-pass") } else { exit(1) }
