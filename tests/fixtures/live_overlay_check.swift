// Headless checks for setup/LiveOverlay.swift. Pure decisions only: no
// window server lookups, no panels, no screens are read.
import AppKit

nonisolated(unsafe) var failures = 0  // single-threaded fixture
func check(_ condition: @autoclosure () -> Bool, _ message: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(message)") }
}

let main = LiveOverlayScreen(frame: CGRect(x: 0, y: 0, width: 1512, height: 982), scale: 2)
// Secondary display to the left and above: negative Quartz origin.
let left = LiveOverlayScreen(frame: CGRect(x: -1920, y: -300, width: 1920, height: 1080), scale: 1)
let windowFrame = CGRect(x: 100, y: 100, width: 800, height: 600)
let target = CGRect(x: 200, y: 200, width: 120, height: 30)
func record(_ number: CGWindowID, pid: pid_t = 42, bounds: CGRect, layer: Int = 0, alpha: Double = 1,
            onscreen: Bool = true) -> LiveOverlayWindowRecord {
    LiveOverlayWindowRecord(number: number, pid: pid, layer: layer, alpha: alpha, bounds: bounds, isOnscreen: onscreen)
}
func request(_ id: CGWindowID = 7, pid: pid_t = 42, window: CGRect = windowFrame, target: CGRect = target,
             number: Int? = 3) -> LiveOverlayRequest {
    LiveOverlayRequest(windowID: id, pid: pid, windowFrame: window, targetFrame: target, number: number)
}
func env(_ windows: [LiveOverlayWindowRecord], screens: [LiveOverlayScreen] = [main, left],
         front: pid_t? = 42, own: Set<CGWindowID> = [99]) -> LiveOverlayEnvironment {
    LiveOverlayEnvironment(windows: windows, screens: screens, frontmostPID: front, ownWindowNumbers: own)
}
func rejection(_ d: LiveOverlayDecision) -> LiveOverlayRejection? {
    if case .reject(let r) = d { return r }
    return nil
}
func layout(_ d: LiveOverlayDecision) -> LiveOverlayLayout? {
    if case .show(let l) = d { return l }
    return nil
}
let base = record(7, bounds: windowFrame)

// Happy path, own panel above the target is ignored.
let ok = LiveOverlayPolicy.evaluate(request(), in: env([record(99, pid: 1, bounds: target.insetBy(dx: -12, dy: -12), layer: 3), base]))
if let l = layout(ok) {
    check(l.panelFrame == CGRect(x: 188, y: 188, width: 144, height: 54), "panel \(l.panelFrame)")
    check(l.ring == CGRect(x: 9, y: 9, width: 126, height: 36), "ring \(l.ring)")
    check(l.cornerRadius == 7, "radius")
    check(l.badgeCenter == CGPoint(x: 9, y: 9), "badge \(String(describing: l.badgeCenter))")
} else { check(false, "happy path rejected \(ok)") }
check(layout(LiveOverlayPolicy.evaluate(request(number: nil), in: env([base])))?.badgeCenter == nil, "no badge without number")

// Request and geometry validation.
check(rejection(LiveOverlayPolicy.evaluate(request(0), in: env([base]))) == .invalidRequest, "window 0")
check(rejection(LiveOverlayPolicy.evaluate(request(pid: 0), in: env([base]))) == .invalidRequest, "pid 0")
check(rejection(LiveOverlayPolicy.evaluate(request(number: 0), in: env([base]))) == .invalidRequest, "badge 0")
check(rejection(LiveOverlayPolicy.evaluate(request(number: 100), in: env([base]))) == .invalidRequest, "badge 100")
for bad in [CGRect(x: CGFloat.nan, y: 0, width: 10, height: 10), CGRect(x: 0, y: 0, width: CGFloat.infinity, height: 10),
            CGRect(x: 0, y: 0, width: 0, height: 10), CGRect(x: 0, y: 0, width: 10, height: -5),
            CGRect.null, CGRect.infinite, CGRect(x: 1e9, y: 0, width: 10, height: 10)] {
    check(rejection(LiveOverlayPolicy.evaluate(request(target: bad), in: env([base]))) == .invalidGeometry, "target \(bad)")
    check(rejection(LiveOverlayPolicy.evaluate(request(window: bad), in: env([base]))) == .invalidGeometry, "window \(bad)")
}
check(rejection(LiveOverlayPolicy.evaluate(request(target: CGRect(x: 1000, y: 1000, width: 10, height: 10)), in: env([base]))) == .targetOutsideWindow, "outside window")
check(rejection(LiveOverlayPolicy.evaluate(request(target: CGRect(x: 899, y: 200, width: 40, height: 30)), in: env([base]))) == .tooSmall, "1pt sliver")

// Clipped to the window edge: ring and panel stay inside the window.
if let l = layout(LiveOverlayPolicy.evaluate(request(target: CGRect(x: 80, y: 90, width: 100, height: 40)), in: env([base]))) {
    check(windowFrame.contains(l.panelFrame), "panel inside window \(l.panelFrame)")
    check(CGRect(origin: .zero, size: l.panelFrame.size).insetBy(dx: LiveOverlayLayout.strokeAllowance, dy: LiveOverlayLayout.strokeAllowance).contains(l.ring), "ring stroke inside panel")
    if let b = l.badgeCenter {
        let r = LiveOverlayLayout.badgeDiameter / 2
        check(b.x >= r && b.y >= r && b.x <= l.panelFrame.width - r && b.y <= l.panelFrame.height - r, "badge inside panel")
    }
} else { check(false, "edge target rejected") }

// Window identity and visibility.
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(8, bounds: windowFrame)]))) == .windowMissing, "other space / gone")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(7, pid: 43, bounds: windowFrame)]))) == .ownerMismatch, "pid reuse")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(7, bounds: windowFrame, onscreen: false)]))) == .windowNotVisible, "offscreen flag")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(7, bounds: windowFrame, alpha: 0)]))) == .windowNotVisible, "transparent")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(7, bounds: windowFrame, layer: 8)]))) == .windowNotVisible, "high layer")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(7, bounds: windowFrame.offsetBy(dx: 5, dy: 0))]))) == .windowMoved, "moved")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(7, bounds: windowFrame.insetBy(dx: 0, dy: -2))]))) == .windowMoved, "resized")
check(layout(LiveOverlayPolicy.evaluate(request(), in: env([record(7, bounds: windowFrame.offsetBy(dx: 0.5, dy: -0.5))]))) != nil, "rounding tolerance")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([base], front: 50))) == .notFrontmost, "other app front")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([base], front: nil))) == .notFrontmost, "no front app")

// Occlusion: unrelated overlays count, transparent and offscreen ones do not.
let cover = record(11, pid: 50, bounds: CGRect(x: 300, y: 210, width: 50, height: 50), layer: 25)
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([cover, base]))) == .occluded, "covered by overlay")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(12, bounds: CGRect(x: 320, y: 200, width: 40, height: 10)), base]))) == .occluded, "same-app sheet covering ring margin")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([record(99, pid: 50, bounds: target), base], own: []))) == .occluded, "unrelated window with our old number is not skipped")
check(layout(LiveOverlayPolicy.evaluate(request(), in: env([record(11, pid: 50, bounds: target, alpha: 0), base]))) != nil, "alpha 0 ignored")
check(layout(LiveOverlayPolicy.evaluate(request(), in: env([record(11, pid: 50, bounds: target, onscreen: false), base]))) != nil, "not onscreen ignored")
check(layout(LiveOverlayPolicy.evaluate(request(), in: env([record(11, pid: 50, bounds: CGRect(x: 600, y: 500, width: 50, height: 50)), base]))) != nil, "non-overlapping window ignored")
check(layout(LiveOverlayPolicy.evaluate(request(), in: env([base, record(13, pid: 50, bounds: target)]))) != nil, "window behind ignored")

// Window list parsing fails closed.
let rows: [[String: Any]] = [
    [kCGWindowNumber as String: NSNumber(value: 11), kCGWindowOwnerPID as String: NSNumber(value: 50),
     kCGWindowLayer as String: NSNumber(value: 25), kCGWindowAlpha as String: NSNumber(value: 0.0),
     kCGWindowIsOnscreen as String: NSNumber(value: true),
     kCGWindowBounds as String: CGRect(x: 0, y: 0, width: 2000, height: 2000).dictionaryRepresentation],
    [kCGWindowNumber as String: NSNumber(value: 12), kCGWindowOwnerPID as String: NSNumber(value: 50)],
    [kCGWindowNumber as String: NSNumber(value: 7), kCGWindowOwnerPID as String: NSNumber(value: 42),
     kCGWindowLayer as String: NSNumber(value: 0), kCGWindowAlpha as String: NSNumber(value: 1.0),
     kCGWindowIsOnscreen as String: NSNumber(value: true), kCGWindowBounds as String: windowFrame.dictionaryRepresentation],
]
let parsed = LiveOverlayWindowRecord.records(from: rows)
check(parsed.count == 3 && parsed[2] == base, "parsed target \(parsed)")
check(parsed[0].alpha == 0 && parsed[0].layer == 25, "parsed overlay")
check(parsed[1].bounds.isInfinite && parsed[1].alpha == 1 && parsed[1].isOnscreen, "malformed row covers all")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env(parsed))) == .occluded, "malformed row in front rejects")
check(layout(LiveOverlayPolicy.evaluate(request(), in: env([parsed[0], parsed[2]]))) != nil, "parsed transparent overlay ignored")
check(LiveOverlayWindowRecord.records(from: [[kCGWindowNumber as String: "x"]])[0].number == 0, "bad number type")

// Multiple displays, negative origins, never spanning two.
let leftWindow = CGRect(x: -1500, y: -200, width: 900, height: 700)
let leftTarget = CGRect(x: -1400, y: -150, width: 200, height: 40)
if let l = layout(LiveOverlayPolicy.evaluate(request(window: leftWindow, target: leftTarget), in: env([record(7, bounds: leftWindow)]))) {
    check(l.panelFrame == CGRect(x: -1412, y: -162, width: 224, height: 64), "negative origin panel \(l.panelFrame)")
} else { check(false, "left display rejected") }
let spanWindow = CGRect(x: -400, y: 100, width: 800, height: 400)
let spanTarget = CGRect(x: -100, y: 200, width: 300, height: 40)
if let l = layout(LiveOverlayPolicy.evaluate(request(window: spanWindow, target: spanTarget), in: env([record(7, bounds: spanWindow)]))) {
    check(main.frame.contains(l.panelFrame), "clipped to the display with most of the target \(l.panelFrame)")
} else { check(false, "spanning target rejected") }
check(rejection(LiveOverlayPolicy.evaluate(request(window: CGRect(x: 5000, y: 0, width: 400, height: 400), target: CGRect(x: 5100, y: 50, width: 50, height: 50)),
                                           in: env([record(7, bounds: CGRect(x: 5000, y: 0, width: 400, height: 400))]))) == .offscreen, "off all displays")
check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([base], screens: []))) == .offscreen, "no displays")

// Coordinates: Quartz <-> AppKit with a 982-point primary display.
check(LiveOverlayCoordinates.flip(CGRect(x: 10, y: 20, width: 30, height: 40), primaryHeight: 982) == CGRect(x: 10, y: 922, width: 30, height: 40), "flip")
check(LiveOverlayCoordinates.flip(left.frame, primaryHeight: 982) == CGRect(x: -1920, y: 202, width: 1920, height: 1080), "flip negative")
let r = CGRect(x: -7, y: -300, width: 11, height: 13)
check(LiveOverlayCoordinates.flip(LiveOverlayCoordinates.flip(r, primaryHeight: 982), primaryHeight: 982) == r, "flip is an involution")

// Revalidation ends rather than follows.
let shown = layout(LiveOverlayPolicy.evaluate(request(), in: env([base])))!
check(LiveOverlayPolicy.recheck(request(), shown: shown, shownScreens: [main, left], in: env([base])) == nil, "unchanged keeps")
check(LiveOverlayPolicy.recheck(request(), shown: shown, shownScreens: [main, left], in: env([base], screens: [main])) == .screenChanged, "display removed")
check(LiveOverlayPolicy.recheck(request(), shown: shown, shownScreens: [main, left],
                                in: env([base], screens: [LiveOverlayScreen(frame: main.frame, scale: 1), left])) == .screenChanged, "scale change")
check(LiveOverlayPolicy.recheck(request(), shown: shown, shownScreens: [main, left], in: env([record(7, bounds: windowFrame.offsetBy(dx: 0, dy: 30))])) == .windowMoved, "moved while shown")
check(LiveOverlayPolicy.recheck(request(), shown: shown, shownScreens: [main, left], in: env([cover, base])) == .occluded, "covered while shown")
check(LiveOverlayPolicy.recheck(request(), shown: shown, shownScreens: [main, left], in: env([], screens: [main, left])) == .windowMissing, "space switch / closed")
check(LiveOverlayPolicy.recheck(request(), shown: shown, shownScreens: [main, left], in: env([base], front: 9)) == .notFrontmost, "app switch")
check(LiveOverlayPolicy.activationEnds(activatedPID: 9, targetPID: 42), "other app activation ends")
check(LiveOverlayPolicy.activationEnds(activatedPID: nil, targetPID: 42), "unknown activation ends")
check(!LiveOverlayPolicy.activationEnds(activatedPID: 42, targetPID: 42), "target activation keeps")

// Lifetime: bounded, latest wins.
let life = LiveOverlayLifetime(generation: 4, shownAt: 100)
check(life.tick(now: 100, currentGeneration: 4) == .revalidate(after: LiveOverlayLifetime.revalidateInterval), "first tick")
if case .revalidate(let d) = life.tick(now: 102.95, currentGeneration: 4) { check(abs(d - 0.05) < 1e-9, "last tick shortened \(d)") }
else { check(false, "last tick") }
check(life.tick(now: 103, currentGeneration: 4) == .expire, "expires at max duration")
check(life.tick(now: TimeInterval.nan, currentGeneration: 4) == .expire, "bad clock expires")
check(life.tick(now: 100.5, currentGeneration: 5) == .stale, "superseded")
check(LiveOverlayLifetime(generation: 1, shownAt: 0, duration: 60).deadline == LiveOverlayLifetime.maximumDuration, "duration capped")
check(LiveOverlayLifetime(generation: 1, shownAt: 0, duration: .infinity).deadline == 0, "infinite duration refused")
check(LiveOverlayLifetime(generation: 1, shownAt: 0, duration: -1).tick(now: 0, currentGeneration: 1) == .expire, "negative duration")

// Repeated shows: LiveOverlayModel decides, a fake panel counts what
// LiveOverlay.show/end would do to the real one (no panel is created).
struct FakePanel {
    var visible = false
    var tracking = false
    var fades = 0        // orderOut + fade in (present)
    var redraws = 0      // in-place setFrame without ordering out (update)
    var visibleHides = 0 // orderOut while the ring was up
    var keeps = 0
    var draws: Int { fades + redraws }

    mutating func hide() {
        if visible { visibleHides += 1 }
        visible = false
        tracking = false
    }
}
func drive(_ model: inout LiveOverlayModel, _ panel: inout FakePanel, _ req: LiveOverlayRequest,
           _ environment: LiveOverlayEnvironment, now: TimeInterval, contrast: Bool = false) -> LiveOverlayStep {
    let step = model.show(req, in: environment, highContrast: contrast, now: now, live: panel.visible && panel.tracking)
    switch step {
    case .keep: panel.keeps += 1
    case .reject: panel.hide()
    case .update: panel.redraws += 1; panel.tracking = true
    case .present: panel.hide(); panel.fades += 1; panel.visible = true; panel.tracking = true
    }
    return step
}
/// One tracker pass: expiry first, then the 100 ms recheck.
func tracker(_ model: inout LiveOverlayModel, _ panel: inout FakePanel, _ environment: LiveOverlayEnvironment,
             now: TimeInterval) {
    switch model.tick(now: now) {
    case .stale: return
    case .expire: model.end(.expired); panel.hide()
    case .revalidate:
        if let reason = model.recheck(in: environment) { model.end(reason); panel.hide() }
    }
}
let steady = env([record(99, pid: 1, bounds: target.insetBy(dx: -12, dy: -12), layer: 3), base])

// 100 identical previews with the tracker running between them.
var m = LiveOverlayModel()
var p = FakePanel()
var steps: [LiveOverlayStep] = []
for i in 0..<100 {
    let now = Double(i) * 0.029
    steps.append(drive(&m, &p, request(), steady, now: now))
    tracker(&m, &p, steady, now: now + 0.01)
}
check(steps.first.map { if case .present = $0 { return true } else { return false } } == true, "first shows")
check(steps.dropFirst().allSatisfy { $0 == .keep }, "repeats keep")
check(p.fades == 1 && p.redraws == 0 && p.visibleHides == 0 && p.keeps == 99 && p.visible, "100 identical \(p)")
check(m.generation == 1 && m.lastRejection == nil, "one generation \(m.generation)")
check(m.shown?.lifetime.deadline == LiveOverlayLifetime.maximumDuration, "repeats never extend the deadline")
print("live-overlay-repeat identical=100 fades=\(p.fades) redraws=\(p.redraws) hides=\(p.visibleHides) keeps=\(p.keeps)")
// The first deadline still ends it; a repeat at or after it starts over.
tracker(&m, &p, steady, now: 2.99)
check(p.visible, "still up before the deadline")
check(drive(&m, &p, request(), steady, now: 3.0) != .keep, "repeat at the deadline is not kept")
check(p.fades == 2 && p.visibleHides == 1, "expired ring faded in again \(p)")
tracker(&m, &p, steady, now: 6.0)
check(!p.visible && m.lastRejection == .expired, "expires")

// Same window, new target or badge: in place, new tracker and deadline.
m = LiveOverlayModel(); p = FakePanel()
_ = drive(&m, &p, request(), steady, now: 0)
let moved = CGRect(x: 200, y: 260, width: 120, height: 30)
if case .update(let l) = drive(&m, &p, request(target: moved), steady, now: 1) {
    check(l.panelFrame == CGRect(x: 188, y: 248, width: 144, height: 54), "updated panel \(l.panelFrame)")
} else { check(false, "target change in place") }
check(m.shown?.lifetime.deadline == 1 + LiveOverlayLifetime.maximumDuration && m.generation == 2, "new target, new deadline")
if case .update(let l) = drive(&m, &p, request(target: moved, number: 4), steady, now: 1.1) {
    check(l == m.shown?.layout && m.shown?.request.number == 4, "badge change")
} else { check(false, "badge change in place") }
if case .update(let l) = drive(&m, &p, request(target: moved, number: nil), steady, now: 1.2) {
    check(l.badgeCenter == nil, "badge removed")
} else { check(false, "badge removal in place") }
check(drive(&m, &p, request(target: moved, number: nil), steady, now: 1.3) == .keep, "then repeats keep")
check(p.fades == 1 && p.redraws == 3 && p.visibleHides == 0, "updates without hiding \(p)")
// Stale tracker tick from before the update does nothing.
check(LiveOverlayLifetime(generation: 1, shownAt: 0).tick(now: 1.5, currentGeneration: m.generation) == .stale, "old tracker stale")

// A preview's ring, then the directive's own answer for the same place at
// 2.9 s: redrawn in place once, with a full deadline from the answer.
func answer(_ req: LiveOverlayRequest = request()) -> LiveOverlayRequest { var r = req; r.final = true; return r }
func isPresentStep(_ s: LiveOverlayStep) -> Bool { if case .present = s { return true }; return false }
check(request().final == false, "requests are previews unless marked")
m = LiveOverlayModel(); p = FakePanel()
_ = drive(&m, &p, request(), steady, now: 0)
for i in 1...28 { check(drive(&m, &p, request(), steady, now: Double(i) * 0.1) == .keep, "partial repeat \(i) keeps") }
check(m.shown?.lifetime.deadline == 3 && m.generation == 1, "partial repeats never renew")
let previewLife = m.shown!.lifetime
let previewLayout = m.shown!.layout
let answerStep = drive(&m, &p, answer(), steady, now: 2.9)
check(answerStep == .update(previewLayout), "final over a shown preview updates in place: \(answerStep)")
check(m.shown?.layout == previewLayout && m.shown?.request.final == true, "answer drawn with the same layout")
check(abs(m.shown!.lifetime.deadline - 5.9) < 1e-9 && m.generation == 2, "fresh 3 s from the answer: \(m.shown!.lifetime.deadline)")
check(p.fades == 1 && p.redraws == 1 && p.visibleHides == 0 && p.visible, "in place, no fade, never hidden \(p)")
// The preview's tracker and deadline are stale now; the answer's own still run.
check(previewLife.tick(now: 3.0, currentGeneration: m.generation) == .stale, "old preview tracker stale")
tracker(&m, &p, steady, now: 3.0)
check(p.visible && m.shown != nil, "preview deadline no longer ends the answer")
// Neither a repeated answer nor a late preview renews it again.
check(drive(&m, &p, answer(), steady, now: 3.5) == .keep, "repeated answer keeps")
check(drive(&m, &p, request(), steady, now: 4.0) == .keep, "late preview keeps")
check(abs(m.shown!.lifetime.deadline - 5.9) < 1e-9 && m.shown?.request.final == true && m.generation == 2,
      "deadline and answer flag unchanged by repeats")
tracker(&m, &p, steady, now: 5.85)
check(p.visible, "answer still up before its deadline")
tracker(&m, &p, steady, now: 5.9)
check(!p.visible && m.lastRejection == .expired && m.shown == nil, "answer expires on its own deadline")
check(p.fades == 1 && p.redraws == 1, "one fade, one in-place redraw overall \(p)")
print("live-overlay-answer at=2.90 deadline=5.90 fades=\(p.fades) redraws=\(p.redraws) hides-before-expiry=0")
// Fresh validation still decides for an answer: a covered place hides it.
m = LiveOverlayModel(); p = FakePanel()
_ = drive(&m, &p, request(), steady, now: 0)
check(drive(&m, &p, answer(), env([cover, base]), now: 2.9) == .reject(.occluded) && !p.visible && m.shown == nil,
      "answer over a now-covered place is refused")
// The preview already expired: the answer is presented anew, not kept.
m = LiveOverlayModel(); p = FakePanel()
_ = drive(&m, &p, request(), steady, now: 0)
tracker(&m, &p, steady, now: 3.0)
check(!p.visible && m.lastRejection == .expired, "preview expired")
check(isPresentStep(drive(&m, &p, answer(), steady, now: 3.1)) && abs(m.shown!.lifetime.deadline - 6.1) < 1e-9,
      "answer after expiry presents with its own deadline")
// An answer with no preview before it is presented as before.
m = LiveOverlayModel(); p = FakePanel()
check(isPresentStep(drive(&m, &p, answer(), steady, now: 0)) && p.fades == 1, "answer alone presents")
check(drive(&m, &p, answer(), steady, now: 1) == .keep && m.shown?.lifetime.deadline == 3, "answer repeat keeps")
// An answer for another place in the same window: in place, as any target change.
m = LiveOverlayModel(); p = FakePanel()
_ = drive(&m, &p, request(), steady, now: 0)
check(drive(&m, &p, answer(request(target: moved)), steady, now: 2.9) == .update(m.shown!.layout)
      && p.fades == 1 && p.visibleHides == 0, "answer for another place updates in place")

// Everything else hides first, or hides for good.
func fresh(_ contrast: Bool = false) -> (LiveOverlayModel, FakePanel) {
    var model = LiveOverlayModel(), panel = FakePanel()
    _ = drive(&model, &panel, request(), steady, now: 0, contrast: contrast)
    return (model, panel)
}
func isPresent(_ s: LiveOverlayStep) -> Bool { if case .present = s { return true }; return false }
let movedWindow = windowFrame.offsetBy(dx: 40, dy: 0)
let movedTarget = target.offsetBy(dx: 40, dy: 0)
var cases: [(String, LiveOverlayRequest, LiveOverlayEnvironment, Bool, TimeInterval, LiveOverlayRejection?)] = [
    ("window moved, request follows", request(window: movedWindow, target: movedTarget),
     env([record(7, bounds: movedWindow)]), false, 0.5, nil),
    ("window resized, request follows", request(window: windowFrame.insetBy(dx: 0, dy: -10)),
     env([record(7, bounds: windowFrame.insetBy(dx: 0, dy: -10))]), false, 0.5, nil),
    ("another window", request(8), env([record(8, bounds: windowFrame), base]), false, 0.5, nil),
    ("another process", request(pid: 43), env([record(7, pid: 43, bounds: windowFrame)], front: 43), false, 0.5, nil),
    ("display added", request(), env([base], screens: [main]), false, 0.5, nil),
    ("contrast changed", request(), steady, true, 0.5, nil),
    ("expired", request(), steady, false, LiveOverlayLifetime.maximumDuration, nil),
    ("window moved, stale request", request(), env([record(7, bounds: movedWindow)]), false, 0.5, .windowMoved),
    ("front lost", request(), env([base], front: 50), false, 0.5, .notFrontmost),
    ("other space", request(), env([]), false, 0.5, .windowMissing),
    ("pid reuse", request(), env([record(7, pid: 43, bounds: windowFrame)]), false, 0.5, .ownerMismatch),
    ("covered", request(), env([cover, base]), false, 0.5, .occluded),
    ("hidden window", request(), env([record(7, bounds: windowFrame, onscreen: false)]), false, 0.5, .windowNotVisible),
    ("bad badge", request(number: 100), steady, false, 0.5, .invalidRequest),
    ("bad target", request(target: CGRect(x: CGFloat.nan, y: 0, width: 1, height: 1)), steady, false, 0.5, .invalidGeometry),
    ("no displays", request(), env([base], screens: []), false, 0.5, .offscreen),
    ("bad clock", request(), steady, false, .nan, nil),
]
for (name, req, environment, contrast, now, rejected) in cases {
    var (model, panel) = fresh()
    let step = drive(&model, &panel, req, environment, now: now, contrast: contrast)
    if let rejected {
        check(step == .reject(rejected) && !panel.visible && panel.visibleHides == 1 && model.shown == nil
              && model.lastRejection == rejected, "\(name) hides: \(step) \(panel)")
        // A repeat of the old ring after a rejection starts over.
        check(isPresent(drive(&model, &panel, request(), steady, now: 0.6)), "\(name) then reshown")
    } else {
        check(isPresent(step) && panel.visibleHides == 1 && panel.fades == 2 && model.generation == 2,
              "\(name) replaces: \(step) \(panel)")
    }
}
// The panel was ordered out behind the model's back, or its tracker stopped.
do {
    var (model, panel) = fresh()
    panel.visible = false
    check(isPresent(drive(&model, &panel, request(), steady, now: 0.5)), "not visible: present again")
    (model, panel) = fresh()
    panel.tracking = false
    check(isPresent(drive(&model, &panel, request(), steady, now: 0.5)), "no tracker: present again")
    (model, panel) = fresh()
    model.end(.cleared); panel.hide()
    check(isPresent(drive(&model, &panel, request(), steady, now: 0.5)) && model.lastRejection == nil, "after clear: present again")
}
// Front loss and display change while kept are still caught by the tracker.
do {
    var (model, panel) = fresh()
    _ = drive(&model, &panel, request(), steady, now: 0.2)
    tracker(&model, &panel, env([base], front: 50), now: 0.3)
    check(!panel.visible && model.lastRejection == .notFrontmost, "tracker front loss")
    (model, panel) = fresh()
    _ = drive(&model, &panel, request(), steady, now: 0.2)
    tracker(&model, &panel, env([base], screens: [main]), now: 0.3)
    check(!panel.visible && model.lastRejection == .screenChanged, "tracker display change")
}
// Pure step: a kept ring needs a fresh show decision; an old layout does not count.
do {
    let (model, _) = fresh()
    let shown = model.shown!
    check(LiveOverlayStep.next(shown: shown, live: true, generation: model.generation, request: request(),
                               decision: .show(shown.layout), screens: shown.screens, highContrast: false, now: 0.5) == .keep, "pure keep")
    check(LiveOverlayStep.next(shown: shown, live: true, generation: model.generation, request: request(),
                               decision: .reject(.occluded), screens: shown.screens, highContrast: false, now: 0.5) == .reject(.occluded), "pure reject wins")
    check(LiveOverlayStep.next(shown: shown, live: true, generation: model.generation + 1, request: request(),
                               decision: .show(shown.layout), screens: shown.screens, highContrast: false, now: 0.5) == .present(shown.layout), "stale generation")
    var shifted = shown.layout
    shifted.panelFrame.origin.x += 1
    check(LiveOverlayStep.next(shown: shown, live: true, generation: model.generation, request: request(),
                               decision: .show(shifted), screens: shown.screens, highContrast: false, now: 0.5) == .update(shifted), "layout drift redraws")
}

// Ring style: previews dashed with gaps the content shows through, answers continuous.
do {
    let ring = CGRect(x: 9, y: 9, width: 206, height: 36)
    for contrast in [false, true] {
        let final = LiveOverlayRingStyle.make(ring: ring, cornerRadius: 7, final: true, highContrast: contrast)
        check(final.dash.isEmpty && final.haloDash.isEmpty, "answer continuous \(final)")
        check(final.line == (contrast ? 3 : 2.5) && final.halo <= LiveOverlayLayout.strokeAllowance * 2, "answer widths \(final)")
        let preview = LiveOverlayRingStyle.make(ring: ring, cornerRadius: 7, final: false, highContrast: contrast)
        check(preview.dash.count == 2 && preview.haloDash.count == 2, "preview dashed \(preview)")
        check(preview.line < final.line && preview.halo <= LiveOverlayLayout.strokeAllowance * 2, "preview lighter \(preview)")
        let period = preview.dash[0] + preview.dash[1]
        let periods = LiveOverlayRingStyle.perimeter(ring, cornerRadius: 7) / period
        check(abs(periods - periods.rounded()) < 1e-6 && periods >= 4, "whole dashes close the outline \(periods)")
        check(abs(preview.haloDash[0] + preview.haloDash[1] - period) < 1e-9, "halo period matches")
        let extra = (preview.halo - preview.line) / 2
        check(abs(preview.haloPhase - extra) < 1e-9 && abs(preview.haloDash[0] - preview.dash[0] - 2 * extra) < 1e-9,
              "halo wraps each dash end")
        check(preview.haloDash[1] >= LiveOverlayRingStyle.minimumVisibleGap, "visible gap \(preview.haloDash)")
    }
    // Tiny ring (minimum layout): still at least four dashes, halo kept whole.
    let tiny = LiveOverlayRingStyle.make(ring: CGRect(x: 3.5, y: 3.5, width: 4, height: 4), cornerRadius: 2,
                                         final: false, highContrast: false)
    let tinyPeriods = LiveOverlayRingStyle.perimeter(CGRect(x: 0, y: 0, width: 4, height: 4), cornerRadius: 2)
        / (tiny.dash[0] + tiny.dash[1])
    check(tiny.dash.count == 2 && abs(tinyPeriods - 4) < 1e-6 && tiny.haloDash.isEmpty, "tiny preview \(tiny)")
    let degenerate = LiveOverlayRingStyle.make(ring: .zero, cornerRadius: 0, final: false, highContrast: false)
    check(degenerate.dash.isEmpty, "empty ring draws nothing dashed")
}

// Phases on one place: preview -> answer redraws once, never back to a preview.
do {
    var model = LiveOverlayModel(), panel = FakePanel()
    _ = drive(&model, &panel, request(), steady, now: 0)
    check(model.shown?.request.final == false, "preview shown as preview")
    let up = drive(&model, &panel, answer(), steady, now: 0.4)
    check(up == .update(model.shown!.layout) && model.shown?.request.final == true, "phase change redraws \(up)")
    let deadline = model.shown!.lifetime.deadline
    // 50 alternating repeats: nothing redraws, the answer stays an answer.
    var flaps = 0
    for i in 0..<50 {
        let req = i % 2 == 0 ? request(number: i % 4 == 0 ? nil : 5) : answer()
        if drive(&model, &panel, req, steady, now: 0.5 + Double(i) * 0.04) != .keep { flaps += 1 }
    }
    check(flaps == 0 && model.shown?.request.final == true && model.shown?.request.number == 3,
          "no flapping, no downgrade, badge kept \(flaps) \(String(describing: model.shown?.request))")
    check(model.shown!.lifetime.deadline == deadline && model.generation == 2, "repeats never extend")
    check(panel.fades == 1 && panel.redraws == 1 && panel.visibleHides == 0, "one fade, one redraw \(panel)")
    print("live-overlay-phase flaps=\(flaps) fades=\(panel.fades) redraws=\(panel.redraws)")
    // A preview of another place is a new place, drawn as a preview.
    if case .update = drive(&model, &panel, request(target: moved), steady, now: 2.6) {
        check(model.shown?.request.final == false, "new place previewed")
    } else { check(false, "preview of another place updates in place") }
    // A covered place still hides the answer, preview or not.
    _ = drive(&model, &panel, answer(), steady, now: 2.7)
    check(drive(&model, &panel, request(), env([cover, base]), now: 2.8) == .reject(.occluded) && !panel.visible,
          "preview over a covered answer hides")
}

// macOS 27 Dock passive backdrop: one layer 20 Dock row exactly the size of
// a display, alpha 1, in front of everything. Passed over only when every
// condition holds, only inside the work area, and only for that one row.
let dockPID: pid_t = 77
let mainArea = LiveOverlayWorkArea(frame: main.frame, visible: CGRect(x: 0, y: 33, width: 1512, height: 880))
let leftArea = LiveOverlayWorkArea(frame: left.frame, visible: CGRect(x: -1920, y: -275, width: 1920, height: 1055))
let dockAreas = [mainArea, leftArea]
let dockApp = LiveOverlayDockApp(pid: dockPID, bundlePath: LiveOverlayPassiveBackdrop.bundlePath,
                                 executablePath: LiveOverlayPassiveBackdrop.executablePath,
                                 isTerminated: false, isActive: false)
func verify(_ major: Int = 27, _ processes: [LiveOverlayDockApp] = [dockApp], front: pid_t? = 42,
            areas: [LiveOverlayWorkArea] = dockAreas) -> LiveOverlayPassiveBackdrop? {
    LiveOverlayPassiveBackdrop.verified(systemMajorVersion: major, processes: processes, frontmostPID: front,
                                        workAreas: areas)
}
let dockBackdrop = verify()
let dockRow = record(500, pid: dockPID, bounds: main.frame, layer: 20)
/// Like env(), with a verified backdrop unless `backdrop` says otherwise.
func denv(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop? = dockBackdrop,
          screens: [LiveOverlayScreen] = [main, left], front: pid_t? = 42) -> LiveOverlayEnvironment {
    var e = env(windows, screens: screens, front: front)
    e.passiveBackdrop = backdrop
    return e
}
do {
    let areas = dockAreas
    let dock = dockApp
    check(LiveOverlayPassiveBackdrop.bundlePath == "/System/Library/CoreServices/Dock.app"
          && LiveOverlayPassiveBackdrop.executablePath == "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock"
          && LiveOverlayPassiveBackdrop.bundleIdentifier == "com.apple.dock" && LiveOverlayPassiveBackdrop.layer == 20
          && LiveOverlayPassiveBackdrop.minimumMajorVersion == 27, "exact identity constants")
    check(dockBackdrop?.pid == dockPID && dockBackdrop?.workAreas == areas, "verified backdrop \(String(describing: dockBackdrop))")
    check(verify(28) != nil, "later macOS")

    // Process side: each condition alone refuses.
    func with(_ change: (inout LiveOverlayDockApp) -> Void) -> LiveOverlayDockApp {
        var p = dock; change(&p); return p
    }
    let refusedProcesses: [(String, LiveOverlayPassiveBackdrop?)] = [
        ("macOS 26", verify(26)),
        ("macOS 0", verify(0)),
        ("no Dock", verify(27, [])),
        ("two Docks", verify(27, [dock, with { $0.pid = 78 }])),
        ("same Dock twice", verify(27, [dock, dock])),
        ("pid 0", verify(27, [with { $0.pid = 0 }])),
        ("negative pid", verify(27, [with { $0.pid = -1 }])),
        ("terminated", verify(27, [with { $0.isTerminated = true }])),
        ("active", verify(27, [with { $0.isActive = true }])),
        ("frontmost", verify(front: dockPID)),
        ("no frontmost app", verify(front: nil)),
        ("frontmost pid 0", verify(front: 0)),
        ("no bundle path", verify(27, [with { $0.bundlePath = nil }])),
        ("other bundle", verify(27, [with { $0.bundlePath = "/Applications/Dock.app" }])),
        ("bundle trailing slash", verify(27, [with { $0.bundlePath = "/System/Library/CoreServices/Dock.app/" }])),
        ("bundle other case", verify(27, [with { $0.bundlePath = "/System/Library/CoreServices/dock.app" }])),
        ("bundle via symlink", verify(27, [with { $0.bundlePath = "/private/System/Library/CoreServices/Dock.app" }])),
        ("no executable", verify(27, [with { $0.executablePath = nil }])),
        ("other executable", verify(27, [with { $0.executablePath = "/tmp/Dock.app/Contents/MacOS/Dock" }])),
        ("helper executable", verify(27, [with {
            $0.executablePath = "/System/Library/CoreServices/Dock.app/Contents/XPCServices/Dock" }])),
        ("no work areas", verify(areas: [])),
        ("work area outside its display", verify(areas: [LiveOverlayWorkArea(frame: main.frame,
                                                                         visible: main.frame.offsetBy(dx: 0, dy: 40))])),
        ("empty work area", verify(areas: [LiveOverlayWorkArea(frame: main.frame, visible: .zero)])),
        ("NaN work area", verify(areas: [LiveOverlayWorkArea(frame: main.frame,
                                                             visible: CGRect(x: CGFloat.nan, y: 0, width: 1, height: 1))])),
    ]
    for (name, result) in refusedProcesses { check(result == nil, "backdrop refused: \(name)") }

    // URL -> path, as NSRunningApplication hands them over. A bundle URL is a
    // directory URL; its path(percentEncoded:) keeps a trailing slash that
    // the exact comparison must not see. Synthetic URLs only: no file access.
    let bundleURL = URL(fileURLWithPath: LiveOverlayPassiveBackdrop.bundlePath, isDirectory: true)
    let executableURL = URL(fileURLWithPath: LiveOverlayPassiveBackdrop.executablePath, isDirectory: false)
    check(bundleURL.path(percentEncoded: false) == LiveOverlayPassiveBackdrop.bundlePath + "/",
          "directory URL keeps its slash in path(percentEncoded:) \(bundleURL.path(percentEncoded: false))")
    check(LiveOverlayPassiveBackdrop.filePath(bundleURL) == LiveOverlayPassiveBackdrop.bundlePath,
          "bundle URL becomes the exact trusted path \(String(describing: LiveOverlayPassiveBackdrop.filePath(bundleURL)))")
    check(LiveOverlayPassiveBackdrop.filePath(executableURL) == LiveOverlayPassiveBackdrop.executablePath,
          "executable URL becomes the exact trusted path")
    let fromURLs = LiveOverlayDockApp(pid: dockPID, bundlePath: LiveOverlayPassiveBackdrop.filePath(bundleURL),
                                      executablePath: LiveOverlayPassiveBackdrop.filePath(executableURL),
                                      isTerminated: false, isActive: false)
    check(verify(27, [fromURLs]) == dockBackdrop && dockBackdrop != nil, "Dock read from directory URLs verifies")
    func fromBundle(_ url: URL?) -> LiveOverlayPassiveBackdrop? {
        verify(27, [with { $0.bundlePath = LiveOverlayPassiveBackdrop.filePath(url) }])
    }
    let refusedURLs: [(String, LiveOverlayPassiveBackdrop?)] = [
        ("nil URL", fromBundle(nil)),
        ("non-file URL", fromBundle(URL(string: "https://example.invalid/System/Library/CoreServices/Dock.app/"))),
        ("other directory", fromBundle(URL(fileURLWithPath: "/Applications/Dock.app", isDirectory: true))),
        ("symlinked prefix", fromBundle(URL(fileURLWithPath: "/private/System/Library/CoreServices/Dock.app",
                                            isDirectory: true))),
        ("other case", fromBundle(URL(fileURLWithPath: "/System/Library/CoreServices/dock.app", isDirectory: true))),
        ("child directory", fromBundle(URL(fileURLWithPath: "/System/Library/CoreServices/Dock.app/Contents",
                                           isDirectory: true))),
        ("dot segment", fromBundle(URL(fileURLWithPath: "/System/Library/CoreServices/./Dock.app", isDirectory: true))),
    ]
    check(LiveOverlayPassiveBackdrop.filePath(nil) == nil
          && LiveOverlayPassiveBackdrop.filePath(URL(string: "https://example.invalid/Dock.app")) == nil,
          "nil and non-file URLs have no path")
    for (name, result) in refusedURLs { check(result == nil, "backdrop refused from URL: \(name)") }
    print("live-overlay-dock-url trusted=1 refused=\(refusedURLs.count)")

    check(env([base]).passiveBackdrop == nil, "the four-field initializer has no exception")
    let plain = layout(LiveOverlayPolicy.evaluate(request(), in: env([base])))

    // Positive: the real-run shape now shows the same ring as with no Dock row.
    let passed = LiveOverlayPolicy.evaluate(request(), in: denv([dockRow, base]))
    check(layout(passed) != nil && layout(passed) == plain, "passive Dock row passed over \(passed)")
    check(layout(LiveOverlayPolicy.evaluate(request(), in: denv([record(99, pid: 1, bounds: target.insetBy(dx: -12, dy: -12), layer: 3),
                                                                 dockRow, base]))) == plain, "with our own panel too")
    check(layout(LiveOverlayPolicy.evaluate(request(number: nil), in: denv([dockRow, base]))) != nil, "ring without badge")
    // Before: the same snapshot without a verified backdrop is still refused.
    check(rejection(LiveOverlayPolicy.evaluate(request(), in: env([dockRow, base]))) == .occluded, "no backdrop: refused as before")
    // On the other display, inside its own work area.
    let leftDock = record(501, pid: dockPID, bounds: left.frame, layer: 20)
    check(layout(LiveOverlayPolicy.evaluate(request(window: leftWindow, target: leftTarget),
                                            in: denv([leftDock, record(7, bounds: leftWindow)]))) != nil, "left display")
    // Exemption is exactly that row, nothing wider.
    let ex = LiveOverlayPolicy.passiveExemptions(above: [dockRow], in: denv([dockRow, base]), targetPID: 42)
    check(ex == [LiveOverlayExemption(record: dockRow, area: mainArea.visible, neighbors: [left.frame])],
          "exemption is the row and work area \(ex)")

    // Negative: each condition alone keeps the row a cover.
    func row(_ change: (inout LiveOverlayWindowRecord) -> Void) -> LiveOverlayWindowRecord {
        var r = dockRow; change(&r); return r
    }
    // The visible Dock bar in the strip below the work area: disjoint from the ring.
    let small = record(502, pid: dockPID, bounds: CGRect(x: 300, y: 913, width: 900, height: 69), layer: 20)
    // A second Dock row that does meet the ring's paint, and a duplicate full row.
    let smallOver = record(507, pid: dockPID, bounds: CGRect(x: 150, y: 190, width: 900, height: 69), layer: 20)
    let duplicate = record(508, pid: dockPID, bounds: main.frame, layer: 20)
    check(layout(LiveOverlayPolicy.evaluate(request(), in: denv([dockRow, small, base]))) == plain,
          "a disjoint Dock bar does not block the ring")
    check(layout(LiveOverlayPolicy.evaluate(request(), in: denv([small, dockRow, base]))) == plain,
          "a disjoint Dock bar in front does not block the ring")
    let refusedRows: [(String, LiveOverlayEnvironment)] = [
        ("layer 19", denv([row { $0.layer = 19 }, base])),
        ("layer 21", denv([row { $0.layer = 21 }, base])),
        ("layer 0", denv([row { $0.layer = 0 }, base])),
        ("layer 25", denv([row { $0.layer = 25 }, base])),
        ("alpha 0.99", denv([row { $0.alpha = 0.99 }, base])),
        ("incomplete row", denv([row { $0.complete = false }, base])),
        ("window number 0", denv([row { $0.number = 0 }, base])),
        ("shifted 1 pt", denv([row { $0.bounds = main.frame.offsetBy(dx: 1, dy: 0) }, base])),
        ("shifted half a point", denv([row { $0.bounds = main.frame.offsetBy(dx: 0, dy: 0.5) }, base])),
        ("partial height", denv([row { $0.bounds.size.height -= 1 }, base])),
        ("partial width", denv([row { $0.bounds = CGRect(x: 0, y: 0, width: 1000, height: 982) }, base])),
        ("larger than the display", denv([row { $0.bounds = main.frame.insetBy(dx: -1, dy: -1) }, base])),
        ("spanning two displays", denv([row { $0.bounds = main.frame.union(left.frame) }, base])),
        ("infinite", denv([row { $0.bounds = .infinite }, base])),
        ("two layer 20 Dock rows", denv([dockRow, smallOver, base])),
        ("second Dock row in front", denv([smallOver, dockRow, base])),
        ("duplicate full Dock row", denv([dockRow, duplicate, base])),
        ("duplicate full Dock row with a disjoint bar", denv([small, duplicate, dockRow, base])),
        ("display list unreadable", denv([dockRow, base], screens: [main, LiveOverlayScreen(frame: .null, scale: 1)])),
        ("displays overlap", denv([dockRow, base], screens: [main, LiveOverlayScreen(frame: CGRect(x: -1000, y: 0, width: 1001, height: 900), scale: 1)])),
        ("same row twice", denv([dockRow, row { $0.number = 503 }, base])),
        ("unknown owner, same shape", denv([record(504, pid: 78, bounds: main.frame, layer: 20), base])),
        ("Dock is the target's owner", denv([record(505, pid: 42, bounds: main.frame, layer: 20), base],
                                            backdrop: LiveOverlayPassiveBackdrop(pid: 42, workAreas: areas))),
        ("backdrop pid 0", denv([row { $0.pid = 0 }, base], backdrop: LiveOverlayPassiveBackdrop(pid: 0, workAreas: areas))),
        ("display list lacks the frame", denv([dockRow, base], screens: [LiveOverlayScreen(frame: main.frame.insetBy(dx: 0, dy: 1), scale: 2), left])),
        ("display listed twice", denv([dockRow, base], screens: [main, main, left])),
        ("work area for another frame", denv([dockRow, base],
                                             backdrop: LiveOverlayPassiveBackdrop(pid: dockPID, workAreas: [leftArea]))),
        ("work area listed twice", denv([dockRow, base],
                                        backdrop: LiveOverlayPassiveBackdrop(pid: dockPID, workAreas: [mainArea, mainArea]))),
        ("work area outside its display", denv([dockRow, base], backdrop: LiveOverlayPassiveBackdrop(pid: dockPID,
            workAreas: [LiveOverlayWorkArea(frame: main.frame, visible: main.frame.insetBy(dx: -2, dy: 0))]))),
    ]
    for (name, environment) in refusedRows {
        check(rejection(LiveOverlayPolicy.evaluate(request(), in: environment)) == .occluded, "still covers: \(name)")
    }
    // Front app is still verified: a valid Dock never stands in for it.
    check(rejection(LiveOverlayPolicy.evaluate(request(), in: denv([dockRow, base], front: 50))) == .notFrontmost, "front app still required")
    check(rejection(LiveOverlayPolicy.evaluate(request(), in: denv([dockRow, base], front: dockPID))) == .notFrontmost, "Dock frontmost refused")
    // Other Dock rows at other layers stay ordinary covers where they overlap.
    let dockSheet = record(506, pid: dockPID, bounds: CGRect(x: 300, y: 210, width: 50, height: 50), layer: 22)
    check(rejection(LiveOverlayPolicy.evaluate(request(), in: denv([dockSheet, dockRow, base]))) == .occluded, "other Dock window covers")

    // Only inside the work area: rings reaching the menu bar or the Dock strip are refused.
    let topWindow = CGRect(x: 100, y: 25, width: 800, height: 600)
    let topTarget = CGRect(x: 200, y: 30, width: 120, height: 30)
    check(layout(LiveOverlayPolicy.evaluate(request(window: topWindow, target: topTarget), in: env([record(7, bounds: topWindow)]))) != nil,
          "menu-bar-adjacent target shows with no Dock row")
    check(rejection(LiveOverlayPolicy.evaluate(request(window: topWindow, target: topTarget),
                                               in: denv([dockRow, record(7, bounds: topWindow)]))) == .occluded, "panel reaching the menu bar")
    let lowWindow = CGRect(x: 100, y: 380, width: 800, height: 600)
    let lowTarget = CGRect(x: 200, y: 900, width: 120, height: 30)
    check(rejection(LiveOverlayPolicy.evaluate(request(window: lowWindow, target: lowTarget),
                                               in: denv([dockRow, record(7, bounds: lowWindow)]))) == .occluded, "panel reaching the Dock strip")
    let edgeTarget = CGRect(x: 200, y: 870, width: 120, height: 30) // panel ends at 912, inside 913
    check(layout(LiveOverlayPolicy.evaluate(request(window: lowWindow, target: edgeTarget),
                                            in: denv([dockRow, record(7, bounds: lowWindow)]))) != nil, "just inside the work area")

    // Real additional obstacles still refuse, in front of or behind the Dock row.
    check(rejection(LiveOverlayPolicy.evaluate(request(), in: denv([cover, dockRow, base]))) == .occluded, "cover in front of the Dock row")
    check(rejection(LiveOverlayPolicy.evaluate(request(), in: denv([dockRow, cover, base]))) == .occluded, "cover behind the Dock row")
    let malformedFront = LiveOverlayWindowRecord.records(from: [[kCGWindowNumber as String: NSNumber(value: 14)]])
    check(rejection(LiveOverlayPolicy.evaluate(request(), in: denv(malformedFront + [dockRow, base]))) == .occluded, "malformed row still covers")
    check(layout(LiveOverlayPolicy.evaluate(request(), in: denv([record(11, pid: 50, bounds: CGRect(x: 600, y: 500, width: 50, height: 50)), dockRow, base]))) != nil,
          "a non-overlapping window still ignored")

    // Parsed rows: a complete row qualifies; any missing key does not.
    func dockRowDict(_ drop: String? = nil) -> [String: Any] {
        var d: [String: Any] = [kCGWindowNumber as String: NSNumber(value: 500), kCGWindowOwnerPID as String: NSNumber(value: dockPID),
                                kCGWindowLayer as String: NSNumber(value: 20), kCGWindowAlpha as String: NSNumber(value: 1.0),
                                kCGWindowIsOnscreen as String: NSNumber(value: true),
                                kCGWindowBounds as String: main.frame.dictionaryRepresentation]
        if let drop { d.removeValue(forKey: drop) }
        return d
    }
    let targetRow: [String: Any] = rows[2]
    check(LiveOverlayWindowRecord.records(from: [dockRowDict()])[0] == dockRow, "parsed Dock row is complete")
    check(layout(LiveOverlayPolicy.evaluate(request(), in: denv(LiveOverlayWindowRecord.records(from: [dockRowDict(), targetRow])))) != nil,
          "parsed Dock row passed over")
    for key in [kCGWindowAlpha as String, kCGWindowLayer as String, kCGWindowBounds as String] {
        let parsedRows = LiveOverlayWindowRecord.records(from: [dockRowDict(key), targetRow])
        check(!parsedRows[0].complete, "missing \(key) is incomplete")
        check(rejection(LiveOverlayPolicy.evaluate(request(), in: denv(parsedRows))) == .occluded, "missing \(key) refused")
    }
    // A row without the on-screen key was never a cover (unchanged rule); it is
    // still marked incomplete, so it can never become the exempt row.
    check(!LiveOverlayWindowRecord.records(from: [dockRowDict(kCGWindowIsOnscreen as String)])[0].complete,
          "missing on-screen is incomplete")

    // Revalidation: the exception is rebuilt each pass and drops at once.
    func shownWithDock() -> (LiveOverlayModel, FakePanel) {
        var model = LiveOverlayModel(), panel = FakePanel()
        _ = drive(&model, &panel, request(), denv([dockRow, base]), now: 0)
        return (model, panel)
    }
    var (dm, dp) = shownWithDock()
    check(dp.visible && dm.shown != nil, "shown past the Dock row")
    tracker(&dm, &dp, denv([dockRow, base]), now: 0.1)
    check(dp.visible, "unchanged keeps")
    tracker(&dm, &dp, denv([base]), now: 0.2)
    check(dp.visible, "Dock row gone keeps")
    tracker(&dm, &dp, denv([small, dockRow, base]), now: 0.25)
    check(dp.visible, "a disjoint Dock bar appearing keeps")
    let ends: [(String, LiveOverlayEnvironment)] = [
        ("real obstacle appears", denv([cover, dockRow, base])),
        ("obstacle behind the Dock row", denv([dockRow, cover, base])),
        ("Dock row shifts", denv([row { $0.bounds = main.frame.offsetBy(dx: 0, dy: 4) }, base])),
        ("Dock row turns partial", denv([row { $0.bounds.size.height = 500 }, base])),
        ("second Dock row", denv([dockRow, smallOver, base])),
        ("duplicate full Dock row", denv([dockRow, duplicate, base])),
        ("Dock no longer verified", denv([dockRow, base], backdrop: nil)),
        ("Dock row changes layer", denv([row { $0.layer = 21 }, base])),
        ("unknown owner takes the shape", denv([record(504, pid: 78, bounds: main.frame, layer: 20), base])),
    ]
    for (name, environment) in ends {
        (dm, dp) = shownWithDock()
        tracker(&dm, &dp, environment, now: 0.1)
        check(!dp.visible && dm.lastRejection == .occluded, "ends: \(name) \(String(describing: dm.lastRejection))")
    }
    (dm, dp) = shownWithDock()
    tracker(&dm, &dp, denv([dockRow, base], front: 50), now: 0.1)
    check(!dp.visible && dm.lastRejection == .notFrontmost, "front loss still ends")
    (dm, dp) = shownWithDock()
    check(drive(&dm, &dp, request(), denv([dockRow, base]), now: 0.5) == .keep, "repeat keeps past the Dock row")
    check(drive(&dm, &dp, request(), denv([cover, dockRow, base]), now: 0.6) == .reject(.occluded) && !dp.visible,
          "repeat with a new obstacle hides")
    print("live-overlay-dock refused-processes=\(refusedProcesses.count) refused-rows=\(refusedRows.count) revalidation-ends=\(ends.count)")
}

// Two 2560 x 1440 displays stacked: the second starts at Quartz y = 1440.
// The top one has the menu bar; the bottom one the Dock, so its work area
// starts at its frame's top and is 46 pt shorter. Each display has its own
// passive Dock row; the real Dock bar sits in the bottom display's strip.
do {
    let top = LiveOverlayScreen(frame: CGRect(x: 0, y: 0, width: 2560, height: 1440), scale: 2)
    let bottom = LiveOverlayScreen(frame: CGRect(x: 0, y: 1440, width: 2560, height: 1440), scale: 2)
    let topArea = LiveOverlayWorkArea(frame: top.frame, visible: CGRect(x: 0, y: 25, width: 2560, height: 1415))
    let bottomArea = LiveOverlayWorkArea(frame: bottom.frame, visible: CGRect(x: 0, y: 1440, width: 2560, height: 1394))
    let stacked = verify(areas: [topArea, bottomArea])
    check(stacked != nil && bottomArea.visible.minY == bottom.frame.minY
          && bottomArea.visible.height == bottom.frame.height - 46, "stacked work areas verify")
    let topRow = record(600, pid: dockPID, bounds: top.frame, layer: 20)
    let bottomRow = record(601, pid: dockPID, bounds: bottom.frame, layer: 20)
    let dockBar = record(602, pid: dockPID, bounds: CGRect(x: 700, y: 2834, width: 1160, height: 46), layer: 20)
    // Overloads, not default arguments: the defaults are locals of this block.
    func senv(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop?,
              screens: [LiveOverlayScreen]) -> LiveOverlayEnvironment {
        var e = env(windows, screens: screens)
        e.passiveBackdrop = backdrop
        return e
    }
    func senv(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop?) -> LiveOverlayEnvironment {
        senv(windows, backdrop: backdrop, screens: [top, bottom])
    }
    func senv(_ windows: [LiveOverlayWindowRecord]) -> LiveOverlayEnvironment {
        senv(windows, backdrop: stacked, screens: [top, bottom])
    }
    let lowWin = CGRect(x: 200, y: 1600, width: 1200, height: 1280)  // reaches the bottom display's Dock strip
    let lowTarget = CGRect(x: 300, y: 1700, width: 120, height: 30)
    let highWin = CGRect(x: 200, y: 200, width: 1200, height: 800)
    let highTarget = CGRect(x: 300, y: 400, width: 120, height: 30)
    let lowBase = record(7, bounds: lowWin), highBase = record(7, bounds: highWin)
    func ring(_ target: CGRect, _ window: CGRect, _ e: LiveOverlayEnvironment) -> LiveOverlayDecision {
        LiveOverlayPolicy.evaluate(request(window: window, target: target), in: e)
    }
    let lowPlain = layout(ring(lowTarget, lowWin, env([lowBase], screens: [top, bottom])))
    let highPlain = layout(ring(highTarget, highWin, env([highBase], screens: [top, bottom])))
    check(lowPlain != nil && highPlain != nil, "stacked rings show with no Dock rows")
    let rows = [topRow, bottomRow, dockBar]
    let both = LiveOverlayPolicy.passiveExemptions(above: ArraySlice(rows), in: senv(rows + [lowBase]), targetPID: 42)
    check(both == [LiveOverlayExemption(record: topRow, area: topArea.visible, neighbors: [bottom.frame]),
                   LiveOverlayExemption(record: bottomRow, area: bottomArea.visible, neighbors: [top.frame])],
          "one exemption per display, the Dock bar is none \(both)")

    // Positive: each display's own row, in any order, with the disjoint Dock bar.
    let shownCases: [(String, LiveOverlayDecision, LiveOverlayLayout?)] = [
        ("bottom display", ring(lowTarget, lowWin, senv(rows + [lowBase])), lowPlain),
        ("bottom display, bar first", ring(lowTarget, lowWin, senv([dockBar, bottomRow, topRow, lowBase])), lowPlain),
        ("top display", ring(highTarget, highWin, senv(rows + [highBase])), highPlain),
        ("top display, bottom row first", ring(highTarget, highWin, senv([bottomRow, dockBar, topRow, highBase])), highPlain),
        ("bottom display, only its row", ring(lowTarget, lowWin, senv([bottomRow, lowBase])), lowPlain),
        ("top display unaffected by a duplicate bottom row",
         ring(highTarget, highWin, senv(rows + [record(603, pid: dockPID, bounds: bottom.frame, layer: 20), highBase])), highPlain),
        ("top display, bottom work area missing",
         ring(highTarget, highWin, senv(rows + [highBase], backdrop: verify(areas: [topArea]))), highPlain),
        ("8 pt above the shared edge",
         ring(CGRect(x: 300, y: 1400, width: 120, height: 20), highWin.union(lowWin), senv(rows + [record(7, bounds: highWin.union(lowWin))])),
         layout(ring(CGRect(x: 300, y: 1400, width: 120, height: 20), highWin.union(lowWin),
                     env([record(7, bounds: highWin.union(lowWin))], screens: [top, bottom])))),
        ("just above the bottom Dock strip",
         ring(CGRect(x: 300, y: 2790, width: 120, height: 30), lowWin, senv(rows + [lowBase])),
         layout(ring(CGRect(x: 300, y: 2790, width: 120, height: 30), lowWin, env([lowBase], screens: [top, bottom])))),
    ]
    for (name, decision, expected) in shownCases {
        check(layout(decision) != nil && layout(decision) == expected, "stacked shows: \(name) \(decision)")
    }

    // Negative: every condition alone still refuses the ring it obstructs.
    func lowWith(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop?,
                 screens: [LiveOverlayScreen]) -> LiveOverlayDecision {
        ring(lowTarget, lowWin, senv(windows + [lowBase], backdrop: backdrop, screens: screens))
    }
    func lowWith(_ windows: [LiveOverlayWindowRecord], backdrop: LiveOverlayPassiveBackdrop?) -> LiveOverlayDecision {
        lowWith(windows, backdrop: backdrop, screens: [top, bottom])
    }
    func lowWith(_ windows: [LiveOverlayWindowRecord], screens: [LiveOverlayScreen]) -> LiveOverlayDecision {
        lowWith(windows, backdrop: stacked, screens: screens)
    }
    func lowWith(_ windows: [LiveOverlayWindowRecord]) -> LiveOverlayDecision {
        lowWith(windows, backdrop: stacked, screens: [top, bottom])
    }
    func shiftedRow(_ change: (inout LiveOverlayWindowRecord) -> Void) -> LiveOverlayWindowRecord {
        var r = bottomRow; change(&r); return r
    }
    let spanWin = highWin.union(lowWin)
    let unreadable = LiveOverlayWindowRecord.records(from: [[kCGWindowNumber as String: NSNumber(value: 604),
                                                             kCGWindowOwnerPID as String: NSNumber(value: dockPID),
                                                             kCGWindowLayer as String: NSNumber(value: 20)]])
    let refusedCases: [(String, LiveOverlayDecision)] = [
        ("no backdrop", lowWith(rows, backdrop: nil)),
        ("Dock bar over the paint", lowWith([topRow, bottomRow, record(602, pid: dockPID, bounds: CGRect(x: 250, y: 1690, width: 1160, height: 46), layer: 20)])),
        ("paint reaching the bottom Dock strip", ring(CGRect(x: 300, y: 2810, width: 120, height: 20), lowWin, senv(rows + [lowBase]))),
        ("cropped at the shared edge (top side)",
         ring(CGRect(x: 300, y: 1410, width: 120, height: 40), spanWin, senv(rows + [record(7, bounds: spanWin)]))),
        ("cropped at the shared edge (bottom side)",
         ring(CGRect(x: 300, y: 1430, width: 120, height: 40), spanWin, senv(rows + [record(7, bounds: spanWin)]))),
        ("touching the shared edge from below",
         ring(CGRect(x: 300, y: 1450, width: 120, height: 30), spanWin, senv(rows + [record(7, bounds: spanWin)]))),
        ("duplicate bottom row", lowWith(rows + [record(603, pid: dockPID, bounds: bottom.frame, layer: 20)])),
        ("duplicate bottom row behind", lowWith([record(603, pid: dockPID, bounds: bottom.frame, layer: 20)] + rows)),
        ("bottom row shifted 1 pt", lowWith([topRow, shiftedRow { $0.bounds = bottom.frame.offsetBy(dx: 0, dy: 1) }, dockBar])),
        ("bottom row partial (work area shape)", lowWith([topRow, shiftedRow { $0.bounds = bottomArea.visible }, dockBar])),
        ("bottom row incomplete", lowWith([topRow, shiftedRow { $0.complete = false }, dockBar])),
        ("bottom row alpha 0.99", lowWith([topRow, shiftedRow { $0.alpha = 0.99 }, dockBar])),
        ("bottom row spans both displays", lowWith([shiftedRow { $0.bounds = top.frame.union(bottom.frame) }, dockBar])),
        ("unreadable Dock row", lowWith(unreadable + rows)),
        ("unknown owner, bottom shape", lowWith(rows + [record(605, pid: 78, bounds: bottom.frame, layer: 20)])),
        ("Dock row on another layer", lowWith(rows + [record(606, pid: dockPID, bounds: bottom.frame, layer: 21)])),
        ("layered overlay over the paint", lowWith([record(607, pid: 50, bounds: CGRect(x: 290, y: 1690, width: 80, height: 40), layer: 25)] + rows)),
        ("extra obstacle behind the rows", lowWith(rows + [record(608, pid: 50, bounds: CGRect(x: 290, y: 1690, width: 80, height: 40))])),
        ("bottom work area missing", lowWith(rows, backdrop: verify(areas: [topArea]))),
        ("work area for the bottom listed twice", lowWith(rows, backdrop: LiveOverlayPassiveBackdrop(pid: dockPID,
                                                                      workAreas: [topArea, bottomArea, bottomArea]))),
        ("displays overlap by 1 pt", lowWith(rows, screens: [top, LiveOverlayScreen(frame: bottom.frame.offsetBy(dx: 0, dy: -1), scale: 2)])),
        ("bottom display listed twice", lowWith(rows, screens: [top, bottom, bottom])),
        ("bottom display unreadable", lowWith(rows, screens: [top, bottom, LiveOverlayScreen(frame: .infinite, scale: 1)])),
    ]
    for (name, decision) in refusedCases {
        check(rejection(decision) == .occluded, "stacked still covers: \(name) \(decision)")
    }
    // The cropped rings do show with no Dock rows at all: only the exception is withheld.
    check(layout(ring(CGRect(x: 300, y: 1410, width: 120, height: 40), spanWin,
                      env([record(7, bounds: spanWin)], screens: [top, bottom]))) != nil, "cropped ring without Dock rows unchanged")

    // Revalidation on the bottom display.
    var sm = LiveOverlayModel(), sp = FakePanel()
    _ = drive(&sm, &sp, request(window: lowWin, target: lowTarget), senv(rows + [lowBase]), now: 0)
    check(sp.visible, "bottom ring shown past both rows and the bar")
    tracker(&sm, &sp, senv([dockBar, topRow, bottomRow, lowBase]), now: 0.1)
    check(sp.visible, "reordered rows keep")
    tracker(&sm, &sp, senv([topRow, bottomRow, record(602, pid: dockPID, bounds: CGRect(x: 250, y: 1690, width: 1160, height: 46), layer: 20), lowBase]), now: 0.2)
    check(!sp.visible && sm.lastRejection == .occluded, "a Dock row moving over the ring ends it")
    print("live-overlay-dual shown=\(shownCases.count) refused=\(refusedCases.count)")
}

if failures == 0 { print("live-overlay-pass") } else { exit(1) }
