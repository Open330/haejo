import AppKit

// Haejo Live target highlighter.
//
// A transient, read-only ring drawn around one element of one window. It never
// activates Haejo, never takes key or main, ignores the mouse, and is not
// shown on other Spaces. Before it appears, and again every 100 ms while it is
// up, the window list must still show the same window of the same process,
// in the same place, frontmost, uncovered and on screen. Any change ends the
// highlight; it does not follow the window. Nothing runs while it is hidden.
// The only window above the target that may be passed over is the macOS 27
// Dock's passive full-display backdrop, under the conditions spelled out at
// LiveOverlayPassiveBackdrop.
//
// All frames are global Quartz/AX points: origin at the top left of the
// primary display, y grows downwards, other displays may have negative
// coordinates. They are never backing pixels.
//
// The decisions below (LiveOverlayPolicy, LiveOverlayLayout,
// LiveOverlayLifetime, LiveOverlayCoordinates, LiveOverlayWindowRecord.records)
// are pure so tests drive them with synthetic window lists and screens.

/// One entry of the on-screen window list, front to back.
struct LiveOverlayWindowRecord: Equatable {
    var number: CGWindowID
    var pid: pid_t
    var layer: Int
    var alpha: Double
    var bounds: CGRect
    var isOnscreen: Bool
    /// Every key the row was read from was present with a number: layer,
    /// alpha and on-screen were reported, not defaulted. Only the passive
    /// backdrop exception looks at it; synthetic records default to true.
    var complete: Bool = true

    /// Parses CGWindowListCopyWindowInfo rows. Only geometry and ownership
    /// keys are read; window names and images are never requested. Rows
    /// missing the number, owner or bounds are dropped; for the target that
    /// means "missing", and for any other window the occlusion check cannot
    /// see it, so it also fails closed by treating a malformed row in front as
    /// a full-screen cover.
    static func records(from rows: [[String: Any]]) -> [LiveOverlayWindowRecord] {
        rows.map { row in
            let number = (row[kCGWindowNumber as String] as? NSNumber)?.uint32Value ?? 0
            let pid = (row[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0
            let layerValue = row[kCGWindowLayer as String] as? NSNumber
            let alphaValue = row[kCGWindowAlpha as String] as? NSNumber
            let onscreenValue = row[kCGWindowIsOnscreen as String] as? NSNumber
            let layer = layerValue?.intValue ?? 0
            let alpha = alphaValue?.doubleValue ?? 1
            let onscreen = onscreenValue?.boolValue ?? false
            var bounds = CGRect.null
            if let dictionary = row[kCGWindowBounds as String] as? NSDictionary,
               let parsed = CGRect(dictionaryRepresentation: dictionary as CFDictionary) {
                bounds = parsed
            }
            if number == 0 || pid <= 0 || !LiveOverlayPolicy.isUsable(bounds) {
                // Unknown shape: assume it covers everything (fail closed).
                return LiveOverlayWindowRecord(number: number, pid: pid, layer: layer, alpha: 1,
                                               bounds: CGRect.infinite, isOnscreen: true, complete: false)
            }
            return LiveOverlayWindowRecord(number: number, pid: pid, layer: layer, alpha: alpha,
                                           bounds: bounds, isOnscreen: onscreen,
                                           complete: layerValue != nil && alphaValue != nil && onscreenValue != nil)
        }
    }
}

/// A display in Quartz points with its backing scale.
struct LiveOverlayScreen: Equatable {
    var frame: CGRect
    var scale: CGFloat
}

struct LiveOverlayRequest: Equatable {
    var windowID: CGWindowID
    var pid: pid_t
    var windowFrame: CGRect
    var targetFrame: CGRect
    var number: Int?
    /// The directive's own answer (a located place or a card), not a preview.
    /// Display only: it never relaxes a check, it only lets the answer's ring
    /// count its full lifetime from the answer.
    var final: Bool = false
}

/// What the window server says right now.
struct LiveOverlayEnvironment: Equatable {
    /// Front to back; must contain the target and every window above it.
    var windows: [LiveOverlayWindowRecord]
    var screens: [LiveOverlayScreen]
    var frontmostPID: pid_t?
    /// The highlighter's own panel; never counts as covering the target.
    var ownWindowNumbers: Set<CGWindowID>
    /// A verified passive Dock backdrop, or nil (the default: no exception).
    var passiveBackdrop: LiveOverlayPassiveBackdrop? = nil
}

/// One display's whole frame and its visible work area (menu bar and Dock
/// excluded, NSScreen.visibleFrame), both in Quartz points.
struct LiveOverlayWorkArea: Equatable {
    var frame: CGRect
    var visible: CGRect
}

/// One running application registered as com.apple.dock, as
/// NSRunningApplication reports it. Paths only; nothing is launched or asked.
struct LiveOverlayDockApp: Equatable {
    var pid: pid_t
    var bundlePath: String?
    var executablePath: String?
    var isTerminated: Bool
    var isActive: Bool
}

/// The macOS 27 Dock keeps one passive, click-through window at layer 20
/// exactly the size of a display with alpha 1. The window server reports it
/// in front of every normal window although it paints nothing there, so the
/// plain occlusion rule refuses every ring. This is the only exception to
/// that rule, and it is narrow:
///
/// - macOS 27 or later;
/// - exactly one running com.apple.dock, at the exact system bundle and
///   executable paths, with a valid live PID that is neither active nor
///   frontmost (the target app must still be frontmost);
/// - the current displays are all readable, distinct and pairwise disjoint
///   (mirrored, overlapping or unreadable displays drop every exception);
/// - per display, exactly one visible Dock-owned row at layer 20 whose bounds
///   equal that display's frame exactly (no tolerance), read completely,
///   alpha exactly 1, with exactly one work area for that frame. A second
///   such row for the same display makes both ordinary covers; partial,
///   shifted, spanning or malformed Dock rows are never exempt and cover
///   wherever they meet the paint (a Dock bar elsewhere does not matter);
/// - and only for paint wholly inside that display's visible work area, so
///   the menu bar and the Dock itself stay protected, and not touching
///   another display (paint cropped at a shared display edge stays covered).
///
/// Every other window, a duplicate Dock row, an unknown owner and a malformed
/// row still cover as before. The window sits above the overlay's panels,
/// so whatever the Dock does draw there covers the ring, never the reverse.
/// It is rebuilt from fresh reads on every check, so revalidation drops the
/// exception the moment any condition fails.
struct LiveOverlayPassiveBackdrop: Equatable {
    static let bundleIdentifier = "com.apple.dock"
    static let bundlePath = "/System/Library/CoreServices/Dock.app"
    static let executablePath = "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock"
    static let layer = 20
    static let minimumMajorVersion = 27

    var pid: pid_t
    var workAreas: [LiveOverlayWorkArea]

    /// Nil unless the process side of the exception holds.
    static func verified(systemMajorVersion: Int, processes: [LiveOverlayDockApp], frontmostPID: pid_t?,
                         workAreas: [LiveOverlayWorkArea]) -> LiveOverlayPassiveBackdrop? {
        guard systemMajorVersion >= minimumMajorVersion, processes.count == 1, let dock = processes.first,
              dock.pid > 0, !dock.isTerminated, !dock.isActive, let frontmostPID, frontmostPID > 0,
              frontmostPID != dock.pid,
              dock.bundlePath == bundlePath, dock.executablePath == executablePath,
              !workAreas.isEmpty,
              workAreas.allSatisfy({ area in
                  LiveOverlayPolicy.isUsable(area.frame) && LiveOverlayPolicy.isUsable(area.visible)
                      && area.frame.contains(area.visible)
              }) else { return nil }
        return LiveOverlayPassiveBackdrop(pid: dock.pid, workAreas: workAreas)
    }

    /// A running app's bundle or executable URL as the plain file path that
    /// `verified` compares exactly. `URL.path` drops the trailing slash a
    /// directory URL carries (`path(percentEncoded:)` keeps it), matching the
    /// helper's reading; nothing is trimmed, resolved or followed, so a
    /// symlinked, relative or other path still fails the exact comparison.
    static func filePath(_ url: URL?) -> String? {
        guard let url, url.isFileURL else { return nil }
        return url.path
    }
}

/// One row the occlusion check may pass over, and the only area where: one
/// display's work area, away from every other display.
struct LiveOverlayExemption: Equatable {
    var record: LiveOverlayWindowRecord
    var area: CGRect
    /// The other current displays' frames; paint within 1 pt of one was
    /// cropped at a shared edge and is never passed over.
    var neighbors: [CGRect] = []
}

enum LiveOverlayRejection: String, Equatable {
    case invalidRequest, invalidGeometry, targetOutsideWindow
    case windowMissing, ownerMismatch, windowNotVisible, windowMoved
    case notFrontmost, offscreen, tooSmall, occluded
    case screenChanged, spaceChanged, appChanged, expired, cleared
    /// A numbered badge would touch a lower number's badge.
    case overlapping
}

/// Panel frame in Quartz points, and ring/badge in the panel's own flipped
/// (y down) coordinates.
struct LiveOverlayLayout: Equatable {
    static let margin: CGFloat = 12          // room for ring outset and badge
    static let ringOutset: CGFloat = 3       // ring sits just outside the target
    static let strokeAllowance: CGFloat = 3.5 // half the widest stroke
    static let badgeDiameter: CGFloat = 18
    static let minimumSide: CGFloat = 4

    var panelFrame: CGRect
    var ring: CGRect
    var cornerRadius: CGFloat
    var badgeCenter: CGPoint?

    /// `target` and `clip` in Quartz points; `clip` is window ∩ screen.
    static func make(target: CGRect, clip: CGRect, hasBadge: Bool) -> LiveOverlayLayout? {
        let visible = target.intersection(clip)
        guard LiveOverlayPolicy.isUsable(visible),
              visible.width >= minimumSide, visible.height >= minimumSide else { return nil }
        let panel = visible.insetBy(dx: -margin, dy: -margin).intersection(clip).integral
            .intersection(clip)
        guard LiveOverlayPolicy.isUsable(panel) else { return nil }
        let drawable = panel.insetBy(dx: strokeAllowance, dy: strokeAllowance)
        let ringGlobal = visible.insetBy(dx: -ringOutset, dy: -ringOutset).intersection(drawable)
        guard LiveOverlayPolicy.isUsable(ringGlobal),
              ringGlobal.width >= minimumSide, ringGlobal.height >= minimumSide else { return nil }
        let ring = ringGlobal.offsetBy(dx: -panel.minX, dy: -panel.minY)
        let radius = min(7, min(ring.width, ring.height) / 2)
        var badge: CGPoint?
        let r = badgeDiameter / 2
        if hasBadge, panel.width >= badgeDiameter, panel.height >= badgeDiameter {
            // Prefer the ring's top-left corner, kept wholly inside the panel.
            let x = min(max(ring.minX, r), panel.width - r)
            let y = min(max(ring.minY, r), panel.height - r)
            badge = CGPoint(x: x, y: y)
        }
        return LiveOverlayLayout(panelFrame: panel, ring: ring, cornerRadius: radius, badgeCenter: badge)
    }
}

/// How the ring is stroked, in panel points. A preview is a thin line of
/// evenly spaced coral dashes, each on its own slightly longer ink halo, so
/// the content shows through every gap. The answer is one continuous coral
/// line on a continuous ink halo. Both stay within strokeAllowance; nothing
/// moves, so reduce motion has nothing to stop here.
struct LiveOverlayRingStyle: Equatable {
    var line: CGFloat
    var halo: CGFloat
    /// Coral dash pattern starting at phase 0; empty draws a continuous line.
    var dash: [CGFloat]
    /// Halo pattern, `haloPhase` ahead of the coral one so it wraps each dash
    /// end; empty draws a continuous halo (gaps too short to show through).
    var haloDash: [CGFloat]
    var haloPhase: CGFloat

    static let minimumDashes = 4
    /// Shortest background run left between two halo dashes.
    static let minimumVisibleGap: CGFloat = 1

    /// Length of the rounded rectangle outline drawn by NSBezierPath.
    static func perimeter(_ ring: CGRect, cornerRadius: CGFloat) -> CGFloat {
        let r = max(0, min(cornerRadius, min(ring.width, ring.height) / 2))
        return 2 * (ring.width + ring.height) - (8 - 2 * .pi) * r
    }

    static func make(ring: CGRect, cornerRadius: CGFloat, final: Bool, highContrast: Bool) -> LiveOverlayRingStyle {
        let line: CGFloat
        let halo: CGFloat
        if final {
            line = highContrast ? 3 : 2.5
            halo = min(line + (highContrast ? 4 : 2), LiveOverlayLayout.strokeAllowance * 2)
            return LiveOverlayRingStyle(line: line, halo: halo, dash: [], haloDash: [], haloPhase: 0)
        }
        line = highContrast ? 2.5 : 2
        halo = min(line + (highContrast ? 3 : 2), LiveOverlayLayout.strokeAllowance * 2)
        let extra = (halo - line) / 2
        // Preferred dash and gap; scaled so a whole number of periods closes
        // the outline without a short or doubled dash at the seam.
        let preferredDash: CGFloat = highContrast ? 7 : 6
        let preferredGap: CGFloat = highContrast ? 6 : 5
        let length = perimeter(ring, cornerRadius: cornerRadius)
        guard length.isFinite, length > 0 else {
            return LiveOverlayRingStyle(line: line, halo: halo, dash: [], haloDash: [], haloPhase: 0)
        }
        let count = max(minimumDashes, Int((length / (preferredDash + preferredGap)).rounded()))
        let scale = length / (CGFloat(count) * (preferredDash + preferredGap))
        let dash = preferredDash * scale, gap = preferredGap * scale
        let haloGap = gap - 2 * extra
        if haloGap < minimumVisibleGap {
            // Tiny ring: the halo stays whole and the coral dashes still read.
            return LiveOverlayRingStyle(line: line, halo: halo, dash: [dash, gap], haloDash: [], haloPhase: 0)
        }
        return LiveOverlayRingStyle(line: line, halo: halo, dash: [dash, gap], haloDash: [dash + 2 * extra, haloGap],
                                    haloPhase: extra)
    }
}

enum LiveOverlayDecision: Equatable {
    case show(LiveOverlayLayout)
    case reject(LiveOverlayRejection)
}

enum LiveOverlayPolicy {
    /// Window bounds from AX and the window server may differ by rounding.
    static let frameTolerance: CGFloat = 1
    static let maximumCoordinate: CGFloat = 100_000
    static let minimumAlpha = 0.01
    static let numbers = 1...99

    static func isUsable(_ rect: CGRect) -> Bool {
        guard !rect.isNull, !rect.isInfinite else { return false }
        let values = [rect.origin.x, rect.origin.y, rect.size.width, rect.size.height]
        return values.allSatisfy { $0.isFinite && abs($0) < maximumCoordinate }
            && rect.size.width > 0 && rect.size.height > 0
    }

    static func sameFrame(_ a: CGRect, _ b: CGRect) -> Bool {
        abs(a.minX - b.minX) <= frameTolerance && abs(a.minY - b.minY) <= frameTolerance
            && abs(a.maxX - b.maxX) <= frameTolerance && abs(a.maxY - b.maxY) <= frameTolerance
    }

    static func evaluate(_ request: LiveOverlayRequest, in environment: LiveOverlayEnvironment) -> LiveOverlayDecision {
        guard request.windowID != 0, request.pid > 0,
              request.number.map(numbers.contains) ?? true else { return .reject(.invalidRequest) }
        guard isUsable(request.windowFrame), isUsable(request.targetFrame) else { return .reject(.invalidGeometry) }
        let inWindow = request.targetFrame.intersection(request.windowFrame)
        guard isUsable(inWindow) else { return .reject(.targetOutsideWindow) }

        guard let index = environment.windows.firstIndex(where: { $0.number == request.windowID }) else {
            return .reject(.windowMissing)
        }
        let window = environment.windows[index]
        guard window.pid == request.pid else { return .reject(.ownerMismatch) }
        // Layer 0 only: the highlight floats just above normal windows, so a
        // target on a higher layer could cover it.
        guard window.isOnscreen, window.alpha >= minimumAlpha, window.layer == 0 else {
            return .reject(.windowNotVisible)
        }
        guard sameFrame(window.bounds, request.windowFrame) else { return .reject(.windowMoved) }
        guard environment.frontmostPID == request.pid else { return .reject(.notFrontmost) }

        // The display holding most of the visible target; never span two.
        var best: (screen: LiveOverlayScreen, area: CGFloat)?
        for screen in environment.screens where isUsable(screen.frame) {
            let part = inWindow.intersection(screen.frame)
            guard isUsable(part) else { continue }
            let area = part.width * part.height
            if area > (best?.area ?? 0) { best = (screen, area) }
        }
        guard let screen = best?.screen else { return .reject(.offscreen) }
        let clip = request.windowFrame.intersection(window.bounds).intersection(screen.frame)
        guard let layout = LiveOverlayLayout.make(target: inWindow, clip: clip, hasBadge: request.number != nil) else {
            return .reject(.tooSmall)
        }

        // Everything the panel may paint must be uncovered. Unrelated
        // overlays count; only our own panel is skipped, and the verified
        // passive Dock backdrop inside its work area.
        let windowsAbove = environment.windows[..<index]
        let exemptions = passiveExemptions(above: windowsAbove, in: environment, targetPID: request.pid)
        for above in windowsAbove {
            if environment.ownWindowNumbers.contains(above.number) && above.number != 0 { continue }
            guard above.isOnscreen, above.alpha >= minimumAlpha else { continue }
            if covers(above, paint: layout.panelFrame, exemptions: exemptions) { return .reject(.occluded) }
        }
        return .show(layout)
    }

    /// The passive Dock rows above the target that may be passed over, at
    /// most one per display, each with the work area it may be passed over
    /// in; empty unless the conditions of LiveOverlayPassiveBackdrop hold for
    /// this snapshot.
    static func passiveExemptions(above: ArraySlice<LiveOverlayWindowRecord>, in environment: LiveOverlayEnvironment,
                                  targetPID: pid_t) -> [LiveOverlayExemption] {
        guard let backdrop = environment.passiveBackdrop, backdrop.pid > 0, targetPID > 0,
              backdrop.pid != targetPID, environment.frontmostPID == targetPID else { return [] }
        // Ambiguous displays (unreadable, listed twice, mirrored or
        // overlapping) drop every exception: no row can be tied to one.
        let displays = environment.screens.map(\.frame)
        guard !displays.isEmpty, displays.allSatisfy(isUsable) else { return [] }
        for (i, a) in displays.enumerated() {
            for b in displays[(i + 1)...] where a == b || isUsable(a.intersection(b)) { return [] }
        }
        let layer = LiveOverlayPassiveBackdrop.layer
        // Every visible Dock row at layer 20, malformed rows too (they parse
        // as visible full covers and are never exempt).
        let rows = above.filter { $0.pid == backdrop.pid && $0.layer == layer && $0.isOnscreen
            && $0.alpha >= minimumAlpha }
        var exemptions: [LiveOverlayExemption] = []
        for display in displays {
            // Exactly one full row for this display; a duplicate keeps both covers.
            let full = rows.filter { $0.bounds == display }
            guard full.count == 1, let row = full.first, row.complete, row.number != 0,
                  rows.filter({ $0.number == row.number }).count == 1,
                  !environment.ownWindowNumbers.contains(row.number), row.alpha == 1, isUsable(row.bounds),
                  environment.screens.filter({ $0.frame == row.bounds }).count == 1 else { continue }
            let areas = backdrop.workAreas.filter { $0.frame == row.bounds }
            guard areas.count == 1, let area = areas.first, isUsable(area.visible),
                  area.frame.contains(area.visible) else { continue }
            exemptions.append(LiveOverlayExemption(record: row, area: area.visible,
                                                   neighbors: displays.filter { $0 != display }))
        }
        return exemptions
    }

    /// Whether a visible window above the target covers `paint`. Unknown
    /// shapes cover everything; an exempt row covers nothing only for paint
    /// wholly inside its own display's work area and clear of every other
    /// display.
    static func covers(_ above: LiveOverlayWindowRecord, paint: CGRect, exemptions: [LiveOverlayExemption]) -> Bool {
        if above.bounds.isInfinite { return true }
        guard above.bounds.intersects(paint) else { return false }
        for exemption in exemptions where above == exemption.record {
            if exemption.area.contains(paint),
               !exemption.neighbors.contains(where: { isUsable($0.intersection(paint.insetBy(dx: -1, dy: -1))) }) {
                return false
            }
        }
        return true
    }

    /// Revalidation while visible: anything that would move or resize the
    /// highlight ends it instead.
    static func recheck(_ request: LiveOverlayRequest, shown: LiveOverlayLayout, shownScreens: [LiveOverlayScreen],
                        in environment: LiveOverlayEnvironment) -> LiveOverlayRejection? {
        guard environment.screens == shownScreens else { return .screenChanged }
        switch evaluate(request, in: environment) {
        case .reject(let reason): return reason
        case .show(let layout): return layout == shown ? nil : .windowMoved
        }
    }

    /// An app activation ends the highlight unless it is the target app.
    static func activationEnds(activatedPID: pid_t?, targetPID: pid_t) -> Bool {
        activatedPID != targetPID
    }
}

/// Bounded revalidation schedule; a newer show() makes older ticks stale.
struct LiveOverlayLifetime: Equatable {
    static let revalidateInterval: TimeInterval = 0.1
    static let maximumDuration: TimeInterval = 3
    /// Numbered marks need longer to read than one ring; never more than this.
    static let marksDuration: TimeInterval = 5

    enum Tick: Equatable {
        case stale
        case expire
        case revalidate(after: TimeInterval)
    }

    var generation: UInt64
    var deadline: TimeInterval

    /// `cap` is the ring's 3 s unless the marks ask for theirs; anything
    /// above marksDuration is cut to it.
    init(generation: UInt64, shownAt: TimeInterval, duration: TimeInterval = maximumDuration,
         cap: TimeInterval = maximumDuration) {
        self.generation = generation
        let limit = cap.isFinite ? min(max(cap, 0), Self.marksDuration) : 0
        let bounded = duration.isFinite ? min(max(duration, 0), limit) : 0
        deadline = shownAt + bounded
    }

    func tick(now: TimeInterval, currentGeneration: UInt64) -> Tick {
        guard generation == currentGeneration else { return .stale }
        guard now.isFinite, now < deadline else { return .expire }
        return .revalidate(after: min(Self.revalidateInterval, deadline - now))
    }
}

/// The highlight on screen, as last validated and drawn.
struct LiveOverlayShown: Equatable {
    var request: LiveOverlayRequest
    var layout: LiveOverlayLayout
    var screens: [LiveOverlayScreen]
    var highContrast: Bool
    var lifetime: LiveOverlayLifetime
}

/// What one show() call does to the panel.
enum LiveOverlayStep: Equatable {
    /// Same ring, freshly validated: nothing is hidden or drawn and the
    /// tracker, observers and deadline stay as they are.
    case keep
    /// Same window, same place, another target or badge: redraw in place
    /// with a new tracker and deadline, without hiding first.
    case update(LiveOverlayLayout)
    /// Hide whatever is up and fade the new ring in.
    case present(LiveOverlayLayout)
    /// Hide whatever is up.
    case reject(LiveOverlayRejection)

    /// `decision` must be a fresh evaluate() of `request` in an environment
    /// with `screens`; a rejection always hides. Reuse needs a ring that is
    /// still up (`live`), not yet expired, on the same displays, drawn with
    /// the same contrast, for the same window of the same process at exactly
    /// the same window frame. Anything else starts over. The first final
    /// answer for the ring a preview put up is redrawn in place once, so it
    /// gets a fresh deadline without a fade; repeats, final or not, never renew.
    static func next(shown: LiveOverlayShown?, live: Bool, generation: UInt64, request: LiveOverlayRequest,
                     decision: LiveOverlayDecision, screens: [LiveOverlayScreen], highContrast: Bool,
                     now: TimeInterval) -> LiveOverlayStep {
        let layout: LiveOverlayLayout
        switch decision {
        case .reject(let reason): return .reject(reason)
        case .show(let shownLayout): layout = shownLayout
        }
        guard let shown, live,
              case .revalidate = shown.lifetime.tick(now: now, currentGeneration: generation),
              shown.screens == screens, shown.highContrast == highContrast,
              shown.request.windowID == request.windowID, shown.request.pid == request.pid,
              shown.request.windowFrame == request.windowFrame else { return .present(layout) }
        // A preview never downgrades the answer's ring for the same place,
        // whatever its badge; it is kept as drawn, with its own deadline.
        if shown.request.final, !request.final,
           shown.layout.panelFrame == layout.panelFrame, shown.layout.ring == layout.ring { return .keep }
        var asked = request
        asked.final = shown.request.final
        let renew = request.final && !shown.request.final
        return asked == shown.request && shown.layout == layout && !renew ? .keep : .update(layout)
    }
}

// MARK: Numbered marks
//
// Read-only number badges for one survey answer: up to 12 small discs, each
// at the top-left corner of one member of a single role in one window. The
// numbers are the role's reading-order ranks from the answer and are never
// changed here. A badge that would be covered, would collide with a lower
// number, or cannot fit inside the window on one display is left out, and
// stays out. Anything that concerns the window as a whole ends all of them.

/// One validated mark: rank and target in global Quartz points.
struct LiveOverlayMark: Equatable {
    var number: Int
    var frame: CGRect
}

struct LiveOverlayMarksRequest: Equatable {
    static let maximumMarks = 12
    static let numbers = 1...12
    static let minimumSide = 4

    var windowID: CGWindowID
    var pid: pid_t
    var windowFrame: CGRect
    var marks: [LiveOverlayMark]

    /// The wire rows `[n, x, y, w, h]`, all checked or nothing: 1...12 rows,
    /// exactly five integers each, numbers strictly increasing within 1...12,
    /// bounded sides of at least 4 points, wholly inside `windowFrame`, and
    /// no two targets overlapping. Nil for anything else.
    init?(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks rows: [[Int]]) {
        guard windowID != 0, pid > 0, LiveOverlayPolicy.isUsable(windowFrame),
              (1...Self.maximumMarks).contains(rows.count) else { return nil }
        let limit = Int(LiveOverlayPolicy.maximumCoordinate)
        var marks: [LiveOverlayMark] = []
        for row in rows {
            // A range check, not abs(), so Int.min cannot trap.
            guard row.count == 5, Self.numbers.contains(row[0]), row.allSatisfy({ $0 > -limit && $0 < limit }),
                  row[3] >= Self.minimumSide, row[4] >= Self.minimumSide,
                  marks.last.map({ $0.number < row[0] }) ?? true else { return nil }
            let frame = CGRect(x: row[1], y: row[2], width: row[3], height: row[4])
            guard LiveOverlayPolicy.isUsable(frame), windowFrame.contains(frame) else { return nil }
            for earlier in marks {
                let both = earlier.frame.intersection(frame)
                if !both.isNull, both.width > 0, both.height > 0 { return nil }
            }
            marks.append(LiveOverlayMark(number: row[0], frame: frame))
        }
        self.windowID = windowID
        self.pid = pid
        self.windowFrame = windowFrame
        self.marks = marks
    }
}

/// One badge as drawn: its own small panel in global Quartz points.
struct LiveOverlayBadge: Equatable {
    static let diameter: CGFloat = 20
    static let padding: CGFloat = 2
    static let side: CGFloat = diameter + 2 * padding

    var number: Int
    var panelFrame: CGRect
    var disc: CGRect { panelFrame.insetBy(dx: Self.padding, dy: Self.padding) }
}

enum LiveOverlayMarksDecision: Equatable {
    /// Badges in number order; `left` maps each left-out number to why.
    case show([LiveOverlayBadge], left: [Int: LiveOverlayRejection])
    case reject(LiveOverlayRejection)
}

/// One step of the marks decision: passes with a value or fails with why.
enum LiveOverlayCheck<Value> {
    case pass(Value)
    case fail(LiveOverlayRejection)
}

enum LiveOverlayMarksPolicy {
    /// Window-wide conditions, the same as for one ring.
    static func windowCheck(_ request: LiveOverlayMarksRequest, in environment: LiveOverlayEnvironment)
        -> LiveOverlayCheck<Int> {
        guard let index = environment.windows.firstIndex(where: { $0.number == request.windowID }) else {
            return .fail(.windowMissing)
        }
        let window = environment.windows[index]
        guard window.pid == request.pid else { return .fail(.ownerMismatch) }
        guard window.isOnscreen, window.alpha >= LiveOverlayPolicy.minimumAlpha, window.layer == 0 else {
            return .fail(.windowNotVisible)
        }
        guard LiveOverlayPolicy.sameFrame(window.bounds, request.windowFrame) else { return .fail(.windowMoved) }
        guard environment.frontmostPID == request.pid else { return .fail(.notFrontmost) }
        guard environment.screens.contains(where: { LiveOverlayPolicy.isUsable($0.frame) }) else {
            return .fail(.offscreen)
        }
        return .pass(index)
    }

    /// Where one mark's badge goes, or why it cannot: centred on the
    /// target's top-left corner, pushed inside the window on the display
    /// holding most of the target, on whole points.
    static func place(_ mark: LiveOverlayMark, window: CGRect, screens: [LiveOverlayScreen])
        -> LiveOverlayCheck<LiveOverlayBadge> {
        var best: (frame: CGRect, area: CGFloat)?
        for screen in screens where LiveOverlayPolicy.isUsable(screen.frame) {
            let part = mark.frame.intersection(screen.frame)
            guard LiveOverlayPolicy.isUsable(part) else { continue }
            if part.width * part.height > (best?.area ?? 0) { best = (screen.frame, part.width * part.height) }
        }
        guard let screen = best?.frame else { return .fail(.offscreen) }
        let raw = window.intersection(screen)
        guard LiveOverlayPolicy.isUsable(raw) else { return .fail(.offscreen) }
        let clip = CGRect(x: raw.minX.rounded(.up), y: raw.minY.rounded(.up),
                          width: raw.maxX.rounded(.down) - raw.minX.rounded(.up),
                          height: raw.maxY.rounded(.down) - raw.minY.rounded(.up))
        let visible = mark.frame.intersection(clip)
        let side = LiveOverlayBadge.side
        guard LiveOverlayPolicy.isUsable(visible), visible.width >= LiveOverlayLayout.minimumSide,
              visible.height >= LiveOverlayLayout.minimumSide, clip.width >= side, clip.height >= side else {
            return .fail(.tooSmall)
        }
        let x = min(max((visible.minX - side / 2).rounded(), clip.minX), clip.maxX - side)
        let y = min(max((visible.minY - side / 2).rounded(), clip.minY), clip.maxY - side)
        return .pass(LiveOverlayBadge(number: mark.number, panelFrame: CGRect(x: x, y: y, width: side, height: side)))
    }

    /// Fresh decision from one window list snapshot, shared by every badge.
    static func evaluate(_ request: LiveOverlayMarksRequest, in environment: LiveOverlayEnvironment)
        -> LiveOverlayMarksDecision {
        let index: Int
        switch windowCheck(request, in: environment) {
        case .fail(let reason): return .reject(reason)
        case .pass(let found): index = found
        }
        let windowsAbove = environment.windows[..<index]
        let exemptions = LiveOverlayPolicy.passiveExemptions(above: windowsAbove, in: environment,
                                                             targetPID: request.pid)
        let above = windowsAbove.filter { record in
            !(environment.ownWindowNumbers.contains(record.number) && record.number != 0)
                && record.isOnscreen && record.alpha >= LiveOverlayPolicy.minimumAlpha
        }
        var kept: [LiveOverlayBadge] = []
        var left: [Int: LiveOverlayRejection] = [:]
        for mark in request.marks {
            switch place(mark, window: request.windowFrame, screens: environment.screens) {
            case .fail(let reason):
                left[mark.number] = reason
            case .pass(let badge):
                // A lower number keeps its place; this one is left out, never renumbered.
                if kept.contains(where: { $0.disc.insetBy(dx: -1, dy: -1).intersects(badge.disc) }) {
                    left[mark.number] = .overlapping
                } else if above.contains(where: {
                    LiveOverlayPolicy.covers($0, paint: badge.panelFrame, exemptions: exemptions)
                }) {
                    left[mark.number] = .occluded
                } else {
                    kept.append(badge)
                }
            }
        }
        if kept.isEmpty {
            return .reject(request.marks.first.flatMap { left[$0.number] } ?? .occluded)
        }
        return .show(kept, left: left)
    }
}

/// The marks on screen, as last validated and drawn.
struct LiveOverlayMarksShown: Equatable {
    var request: LiveOverlayMarksRequest
    var badges: [LiveOverlayBadge]
    var screens: [LiveOverlayScreen]
    var highContrast: Bool
    var lifetime: LiveOverlayLifetime
}

/// What one tracker pass does.
enum LiveOverlayRevalidation: Equatable {
    case keep
    /// Hide these badges for good; the others stay.
    case hide([Int])
    /// Hide everything.
    case end(LiveOverlayRejection)
}

/// The highlighter's state without AppKit, so tests drive the same code the
/// panel follows. A newer generation makes older ticks and observers stale.
/// One ring or one set of marks is up at a time, never both.
struct LiveOverlayModel {
    private(set) var generation: UInt64 = 0
    private(set) var shown: LiveOverlayShown?
    private(set) var marks: LiveOverlayMarksShown?
    /// Why the last highlight did not appear or ended; nil while shown.
    private(set) var lastRejection: LiveOverlayRejection?

    /// `live` says the panel is still ordered in with its tracker running.
    mutating func show(_ request: LiveOverlayRequest, in environment: LiveOverlayEnvironment, highContrast: Bool,
                       now: TimeInterval, live: Bool) -> LiveOverlayStep {
        let step = LiveOverlayStep.next(shown: shown, live: live, generation: generation, request: request,
                                        decision: LiveOverlayPolicy.evaluate(request, in: environment),
                                        screens: environment.screens, highContrast: highContrast, now: now)
        switch step {
        case .keep:
            break
        case .reject(let reason):
            generation &+= 1
            shown = nil
            marks = nil
            lastRejection = reason
        case .present(let layout), .update(let layout):
            generation &+= 1
            marks = nil
            shown = LiveOverlayShown(request: request, layout: layout, screens: environment.screens,
                                     highContrast: highContrast,
                                     lifetime: LiveOverlayLifetime(generation: generation, shownAt: now))
            lastRejection = nil
        }
        return step
    }

    /// Always starts over: whatever was up goes, and the marks that pass now
    /// get one fixed lifetime. Returns the numbers to draw, [] for none.
    mutating func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks rows: [[Int]],
                            in environment: LiveOverlayEnvironment, highContrast: Bool,
                            now: TimeInterval) -> [Int] {
        generation &+= 1
        shown = nil
        marks = nil
        guard let request = LiveOverlayMarksRequest(windowID: windowID, pid: pid, windowFrame: windowFrame,
                                                    marks: rows) else {
            lastRejection = .invalidRequest
            return []
        }
        switch LiveOverlayMarksPolicy.evaluate(request, in: environment) {
        case .reject(let reason):
            lastRejection = reason
            return []
        case .show(let badges, _):
            marks = LiveOverlayMarksShown(request: request, badges: badges, screens: environment.screens,
                                          highContrast: highContrast,
                                          lifetime: LiveOverlayLifetime(generation: generation, shownAt: now,
                                                                        duration: LiveOverlayLifetime.marksDuration,
                                                                        cap: LiveOverlayLifetime.marksDuration))
            lastRejection = nil
            return badges.map(\.number)
        }
    }

    mutating func end(_ reason: LiveOverlayRejection) {
        generation &+= 1
        if shown != nil || marks != nil { lastRejection = reason }
        shown = nil
        marks = nil
    }

    func tick(now: TimeInterval) -> LiveOverlayLifetime.Tick {
        (shown?.lifetime ?? marks?.lifetime)?.tick(now: now, currentGeneration: generation) ?? .stale
    }

    /// Nil while the ring may stay; otherwise why it must end.
    func recheck(in environment: LiveOverlayEnvironment) -> LiveOverlayRejection? {
        guard let shown else { return .cleared }
        return LiveOverlayPolicy.recheck(shown.request, shown: shown.layout, shownScreens: shown.screens,
                                         in: environment)
    }

    /// One tracker pass from one snapshot. The ring keeps its own rule. For
    /// marks, window-wide changes end all; a badge now covered, or placed
    /// differently, is hidden for good; a badge left out is never added.
    mutating func revalidate(in environment: LiveOverlayEnvironment) -> LiveOverlayRevalidation {
        if shown != nil { return recheck(in: environment).map { .end($0) } ?? .keep }
        guard var current = marks else { return .end(.cleared) }
        guard environment.screens == current.screens else { return .end(.screenChanged) }
        // Only the badges still up are judged, so one left out earlier can
        // neither come back nor push a shown one out.
        var narrowed = current.request
        narrowed.marks.removeAll { mark in !current.badges.contains { $0.number == mark.number } }
        let still: [LiveOverlayBadge]
        switch LiveOverlayMarksPolicy.evaluate(narrowed, in: environment) {
        case .reject(let reason): return .end(reason)
        case .show(let badges, _): still = badges
        }
        let gone = current.badges.filter { !still.contains($0) }.map(\.number)
        guard !gone.isEmpty else { return .keep }
        current.badges.removeAll { gone.contains($0.number) }
        guard !current.badges.isEmpty else { return .end(.occluded) }
        marks = current
        return .hide(gone)
    }
}

enum LiveOverlayCoordinates {
    /// Quartz (y down from the primary display's top) <-> AppKit (y up from
    /// its bottom). The same formula converts both ways.
    static func flip(_ rect: CGRect, primaryHeight: CGFloat) -> CGRect {
        CGRect(x: rect.minX, y: primaryHeight - rect.maxY, width: rect.width, height: rect.height)
    }
}

// MARK: - AppKit

private final class LiveOverlayPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

private final class LiveOverlayView: NSView {
    static let coral = NSColor(srgbRed: 250/255, green: 107/255, blue: 59/255, alpha: 1)
    static let ink = NSColor(srgbRed: 27/255, green: 33/255, blue: 28/255, alpha: 1)
    /// Outer corner radius of the ring's number badge.
    static let badgeCorner: CGFloat = 3.5

    var layout: LiveOverlayLayout?
    var number: Int?
    var highContrast = false
    /// The directive's answer (continuous line) rather than a preview (dashes).
    var final = false

    override var isFlipped: Bool { true }
    override var isOpaque: Bool { false }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    private static func dash(_ path: NSBezierPath, _ pattern: [CGFloat], phase: CGFloat) {
        if pattern.isEmpty {
            path.setLineDash(nil, count: 0, phase: 0)
        } else {
            path.setLineDash(pattern, count: pattern.count, phase: phase)
        }
    }

    /// Takes everything it draws from the model's shown ring.
    func apply(_ shown: LiveOverlayShown) {
        layout = shown.layout
        number = shown.request.number
        highContrast = shown.highContrast
        final = shown.request.final
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let layout else { return }
        let ring = NSBezierPath(roundedRect: layout.ring, xRadius: layout.cornerRadius, yRadius: layout.cornerRadius)
        let style = LiveOverlayRingStyle.make(ring: layout.ring, cornerRadius: layout.cornerRadius, final: final,
                                              highContrast: highContrast)
        ring.lineCapStyle = .butt
        // Ink halo under a coral line: legible on light, dark and coral content.
        Self.ink.withAlphaComponent(highContrast ? 1 : 0.85).setStroke()
        ring.lineWidth = style.halo
        Self.dash(ring, style.haloDash, phase: style.haloPhase)
        ring.stroke()
        Self.coral.setStroke()
        ring.lineWidth = style.line
        Self.dash(ring, style.dash, phase: 0)
        ring.stroke()

        // The ring's badge is a rounded square in the same 18 pt bounds, so
        // it never reads as a survey number disc.
        guard let center = layout.badgeCenter, let number else { return }
        let d = LiveOverlayLayout.badgeDiameter
        let corner = Self.badgeCorner - 0.75
        let tile = NSBezierPath(roundedRect: CGRect(x: center.x - d/2, y: center.y - d/2, width: d, height: d)
            .insetBy(dx: 0.75, dy: 0.75), xRadius: corner, yRadius: corner)
        Self.coral.setFill()
        tile.fill()
        Self.ink.setStroke()
        tile.lineWidth = 1.5
        tile.stroke()
        // Ink on coral is 5.65:1.
        let text = NSAttributedString(string: String(number), attributes: [
            .font: NSFont.monospacedDigitSystemFont(ofSize: number > 9 ? 9.5 : 11, weight: .bold),
            .foregroundColor: Self.ink,
        ])
        let size = text.size()
        text.draw(at: CGPoint(x: center.x - size.width/2, y: center.y - size.height/2))
    }
}

/// One numbered badge: a coral disc with an ink edge, a thin light rim for
/// dark and coral content, and a bold ink number (ink on coral is 5.65:1).
private final class LiveOverlayMarkView: NSView {
    var number: Int?
    var highContrast = false

    override var isFlipped: Bool { true }
    override var isOpaque: Bool { false }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func draw(_ dirtyRect: NSRect) {
        guard let number, LiveOverlayMarksRequest.numbers.contains(number) else { return }
        let disc = bounds.insetBy(dx: LiveOverlayBadge.padding, dy: LiveOverlayBadge.padding)
        NSColor.white.withAlphaComponent(highContrast ? 1 : 0.9).setFill()
        NSBezierPath(ovalIn: disc.insetBy(dx: -1, dy: -1)).fill()
        LiveOverlayView.coral.setFill()
        NSBezierPath(ovalIn: disc).fill()
        let edge: CGFloat = highContrast ? 2.25 : 1.5
        let rim = NSBezierPath(ovalIn: disc.insetBy(dx: edge / 2, dy: edge / 2))
        rim.lineWidth = edge
        LiveOverlayView.ink.setStroke()
        rim.stroke()
        let text = NSAttributedString(string: String(number), attributes: [
            // Two digits stay bold and a little smaller so they clear the
            // thicker high-contrast rim; one digit gets the heavier weight.
            .font: NSFont.monospacedDigitSystemFont(ofSize: number > 9 ? (highContrast ? 10 : 10.5) : 12,
                                                    weight: highContrast && number <= 9 ? .heavy : .bold),
            .foregroundColor: LiveOverlayView.ink,
            .kern: number > 9 ? -0.4 : 0,
        ])
        let size = text.size()
        text.draw(at: CGPoint(x: disc.midX - size.width / 2, y: disc.midY - size.height / 2))
    }
}

/// Shows one highlight, or one set of numbered marks, at a time. Call from
/// the main actor only.
@MainActor
final class LiveOverlay {
    /// Why the last highlight did not appear or ended; nil while shown.
    var lastRejection: LiveOverlayRejection? { model.lastRejection }
    var isShowing: Bool { model.shown != nil }
    /// Whether numbered marks are up right now.
    var isShowingMarks: Bool { model.marks != nil }

    private let panel: LiveOverlayPanel
    private let view = LiveOverlayView()
    private var model = LiveOverlayModel()
    private var tracker: Task<Void, Never>?
    private var observers: [(NotificationCenter, NSObjectProtocol)] = []
    /// Made on first use, reused, never more than 12.
    private var markPanels: [(panel: LiveOverlayPanel, view: LiveOverlayMarkView)] = []

    init() {
        panel = Self.makePanel()
        panel.contentView = view
        view.setAccessibilityElement(false)
    }

    private static func makePanel() -> LiveOverlayPanel {
        let panel = LiveOverlayPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                                     backing: .buffered, defer: false)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.ignoresMouseEvents = true
        panel.isReleasedWhenClosed = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.animationBehavior = .none
        // Current Space only; never canJoinAllSpaces.
        panel.collectionBehavior = [.transient, .ignoresCycle, .fullScreenAuxiliary]
        panel.setAccessibilityElement(false)
        return panel
    }

    isolated deinit {
        stopTracking()
        panel.orderOut(nil)
        for entry in markPanels { entry.panel.orderOut(nil) }
    }

    /// Highlights `targetFrame` inside window `windowID` of `pid`. Frames are
    /// global Quartz/AX points (y down). Latest call wins. If anything is not
    /// unambiguous (wrong owner, moved, other Space, not frontmost, covered,
    /// off screen, invalid geometry) nothing is shown and `lastRejection`
    /// says why. `number` (1...99) adds a badge. Every call is validated
    /// afresh; a repeat of the ring already up is left as is (same deadline),
    /// and a new target or badge in the same unmoved window is redrawn in
    /// place. Any other change hides the old ring first.
    func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, number: Int? = nil) {
        show(windowID: windowID, pid: pid, windowFrame: windowFrame, targetFrame: targetFrame, number: number,
             final: false)
    }

    /// As above; `final` marks the directive's own answer, drawn as a
    /// continuous line where a preview is dashed. Its ring over a still-shown
    /// preview of the same place is redrawn in place with a fresh deadline,
    /// and a later preview of that place leaves it as it is. Validation and
    /// rejection are exactly the same.
    func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, number: Int?,
              final: Bool) {
        let request = LiveOverlayRequest(windowID: windowID, pid: pid, windowFrame: windowFrame,
                                         targetFrame: targetFrame, number: number, final: final)
        let screens = Self.screens()
        let highContrast = NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
        let step = model.show(request, in: environment(for: windowID, screens: screens), highContrast: highContrast,
                              now: ProcessInfo.processInfo.systemUptime, live: panel.isVisible && tracker != nil)
        switch step {
        case .keep:
            return
        case .reject:
            hide()
            return
        case .present, .update:
            break
        }
        stopTracking()
        guard let primaryHeight = NSScreen.screens.first?.frame.height, let shown = model.shown else {
            end(.offscreen)
            return
        }
        // The model's shown ring, not the call, says preview or answer, so a
        // phase change redraws even for the same place.
        if case .update = step {
            redraw(shown, primaryHeight: primaryHeight)
        } else {
            panel.orderOut(nil)
            present(shown, primaryHeight: primaryHeight)
        }
        startTracking()
    }

    /// Hides the highlight immediately and stops all tracking.
    func clear() {
        end(.cleared)
    }

    /// Numbers members of one role in window `windowID` of `pid`, read only.
    /// `marks` are the survey answer's rows `[n, x, y, w, h]` in global
    /// Quartz points; anything malformed refuses all of them. Whatever was up
    /// (a ring or older marks) is hidden first. Badges that would be covered
    /// (the Haejo panel included), collide with a lower number or not fit
    /// in the window are left out without renumbering. Returns the numbers
    /// actually drawn, [] if none. They last at most 5 s, are rechecked
    /// every 0.1 s from one window list read, lose any badge that becomes
    /// covered and all of them on any window, app, Space or display change,
    /// and go with clear() like the ring.
    @discardableResult
    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int] {
        hide()
        let screens = Self.screens()
        let highContrast = NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
        let numbers = model.showMarks(windowID: windowID, pid: pid, windowFrame: windowFrame, marks: marks,
                                      in: environment(for: windowID, screens: screens), highContrast: highContrast,
                                      now: ProcessInfo.processInfo.systemUptime)
        guard let shown = model.marks else { return [] }
        guard let primaryHeight = NSScreen.screens.first?.frame.height else {
            end(.offscreen)
            return []
        }
        presentMarks(shown, primaryHeight: primaryHeight)
        startTracking()
        return numbers
    }

    // MARK: Private

    private func end(_ reason: LiveOverlayRejection) {
        model.end(reason)
        hide()
    }

    private func hide() {
        stopTracking()
        panel.orderOut(nil)
        view.layout = nil
        orderOutMarks()
    }

    private func orderOutMarks() {
        for entry in markPanels where entry.view.number != nil || entry.panel.isVisible {
            entry.panel.orderOut(nil)
            entry.view.number = nil
        }
    }

    /// Hides these badges for good; the rest stay as drawn.
    private func hideMarks(_ numbers: [Int]) {
        for entry in markPanels where entry.view.number.map(numbers.contains) == true {
            entry.panel.orderOut(nil)
            entry.view.number = nil
        }
    }

    private func presentMarks(_ shown: LiveOverlayMarksShown, primaryHeight: CGFloat) {
        let fade = !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        var drawn: [LiveOverlayPanel] = []
        for (index, badge) in shown.badges.prefix(LiveOverlayMarksRequest.maximumMarks).enumerated() {
            if index == markPanels.count {
                let view = LiveOverlayMarkView()
                view.setAccessibilityElement(false)
                let panel = Self.makePanel()
                panel.contentView = view
                markPanels.append((panel, view))
            }
            let entry = markPanels[index]
            entry.view.number = badge.number
            entry.view.highContrast = shown.highContrast
            entry.view.needsDisplay = true
            entry.panel.setFrame(LiveOverlayCoordinates.flip(badge.panelFrame, primaryHeight: primaryHeight),
                                 display: false)
            entry.panel.alphaValue = fade ? 0 : 1
            entry.panel.orderFrontRegardless()
            drawn.append(entry.panel)
        }
        guard fade else { return }
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0.12
            context.timingFunction = CAMediaTimingFunction(name: .easeOut)
            for panel in drawn { panel.animator().alphaValue = 1 }
        }
    }

    /// Moves the visible panel to the new ring without ordering it out or
    /// fading it again.
    private func redraw(_ shown: LiveOverlayShown, primaryHeight: CGFloat) {
        view.apply(shown)
        panel.setFrame(LiveOverlayCoordinates.flip(shown.layout.panelFrame, primaryHeight: primaryHeight),
                       display: true)
        // Same frame: setFrame alone would not repaint the new phase.
        view.display()
    }

    private func present(_ shown: LiveOverlayShown, primaryHeight: CGFloat) {
        let workspace = NSWorkspace.shared
        orderOutMarks()   // a ring replaces any marks
        view.apply(shown)
        panel.setFrame(LiveOverlayCoordinates.flip(shown.layout.panelFrame, primaryHeight: primaryHeight),
                       display: false)
        if workspace.accessibilityDisplayShouldReduceMotion {
            panel.alphaValue = 1
            panel.orderFrontRegardless()
            return
        }
        panel.alphaValue = 0
        panel.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0.12
            context.timingFunction = CAMediaTimingFunction(name: .easeOut)
            panel.animator().alphaValue = 1
        }
    }

    private func startTracking() {
        // One loop for whichever is up, the ring or the marks; one window
        // list read per pass, shared by every badge.
        guard let lifetime = model.shown?.lifetime ?? model.marks?.lifetime else { return }
        let windowID = model.shown?.request.windowID ?? model.marks?.request.windowID ?? 0
        tracker = Task { @MainActor [weak self] in
            while true {
                guard let self else { return }
                let tick = lifetime.tick(now: ProcessInfo.processInfo.systemUptime, currentGeneration: self.model.generation)
                guard case .revalidate(let delay) = tick else {
                    if tick == .expire { self.end(.expired) }
                    return
                }
                try? await Task.sleep(nanoseconds: UInt64(max(delay, 0.01) * 1_000_000_000))
                if Task.isCancelled || lifetime.generation != self.model.generation { return }
                guard self.model.shown != nil || self.model.marks != nil else { return }
                let screens = Self.screens()
                switch self.model.revalidate(in: self.environment(for: windowID, screens: screens)) {
                case .keep:
                    break
                case .hide(let numbers):
                    self.hideMarks(numbers)
                case .end(let reason):
                    self.end(reason)
                    return
                }
            }
        }

        let workspace = NSWorkspace.shared.notificationCenter
        let target = model.shown?.request.pid ?? model.marks?.request.pid ?? 0
        observe(workspace, NSWorkspace.activeSpaceDidChangeNotification) { overlay, _ in overlay.end(.spaceChanged) }
        observe(workspace, NSWorkspace.sessionDidResignActiveNotification) { overlay, _ in overlay.end(.appChanged) }
        observe(workspace, NSWorkspace.didActivateApplicationNotification) { overlay, pid in
            if LiveOverlayPolicy.activationEnds(activatedPID: pid, targetPID: target) { overlay.end(.appChanged) }
        }
        observe(workspace, NSWorkspace.didHideApplicationNotification) { overlay, pid in
            if pid == target { overlay.end(.windowNotVisible) }
        }
        observe(NotificationCenter.default, NSApplication.didChangeScreenParametersNotification) { overlay, _ in
            overlay.end(.screenChanged)
        }
    }

    private func observe(_ center: NotificationCenter, _ name: Notification.Name,
                         _ handler: @escaping @MainActor (LiveOverlay, pid_t?) -> Void) {
        let owner = model.generation
        let token = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] note in
            let pid = (note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication)?.processIdentifier
            MainActor.assumeIsolated {
                guard let self, self.model.generation == owner,
                      self.model.shown != nil || self.model.marks != nil else { return }
                handler(self, pid)
            }
        }
        observers.append((center, token))
    }

    private func stopTracking() {
        tracker?.cancel()
        tracker = nil
        for (center, token) in observers { center.removeObserver(token) }
        observers.removeAll()
    }

    private func environment(for windowID: CGWindowID, screens: [LiveOverlayScreen]) -> LiveOverlayEnvironment {
        // The target plus everything above it, front to back. Geometry and
        // ownership only; no names, no images.
        let rows = CGWindowListCopyWindowInfo([.optionOnScreenAboveWindow, .optionIncludingWindow], windowID)
            as? [[String: Any]] ?? []
        var own = Set<CGWindowID>()
        for window in [panel] + markPanels.map(\.panel) where window.windowNumber > 0 {
            own.insert(CGWindowID(window.windowNumber))
        }
        let records = LiveOverlayWindowRecord.records(from: rows)
        let frontmost = NSWorkspace.shared.frontmostApplication?.processIdentifier
        // The Dock is only looked up when a layer 20 row is above the target.
        let backdrop = records.contains { $0.layer == LiveOverlayPassiveBackdrop.layer }
            ? Self.passiveBackdrop(frontmostPID: frontmost) : nil
        return LiveOverlayEnvironment(windows: records, screens: screens, frontmostPID: frontmost,
                                      ownWindowNumbers: own, passiveBackdrop: backdrop)
    }

    /// Process side of the passive Dock exception, read afresh on each check:
    /// the OS version, the running applications registered as the Dock (their
    /// bundle and executable paths, PID and state) and every display's visible
    /// frame. Nothing is launched, activated, asked or captured.
    private static func passiveBackdrop(frontmostPID: pid_t?) -> LiveOverlayPassiveBackdrop? {
        let major = ProcessInfo.processInfo.operatingSystemVersion.majorVersion
        guard major >= LiveOverlayPassiveBackdrop.minimumMajorVersion,
              let primaryHeight = NSScreen.screens.first?.frame.height else { return nil }
        let processes = NSRunningApplication
            .runningApplications(withBundleIdentifier: LiveOverlayPassiveBackdrop.bundleIdentifier)
            .map { app in
                LiveOverlayDockApp(pid: app.processIdentifier,
                                   bundlePath: LiveOverlayPassiveBackdrop.filePath(app.bundleURL),
                                   executablePath: LiveOverlayPassiveBackdrop.filePath(app.executableURL),
                                   isTerminated: app.isTerminated, isActive: app.isActive)
            }
        let areas = NSScreen.screens.map {
            LiveOverlayWorkArea(frame: LiveOverlayCoordinates.flip($0.frame, primaryHeight: primaryHeight),
                                visible: LiveOverlayCoordinates.flip($0.visibleFrame, primaryHeight: primaryHeight))
        }
        return LiveOverlayPassiveBackdrop.verified(systemMajorVersion: major, processes: processes,
                                                   frontmostPID: frontmostPID, workAreas: areas)
    }

    private static func screens() -> [LiveOverlayScreen] {
        guard let primaryHeight = NSScreen.screens.first?.frame.height else { return [] }
        return NSScreen.screens.map {
            LiveOverlayScreen(frame: LiveOverlayCoordinates.flip($0.frame, primaryHeight: primaryHeight),
                              scale: $0.backingScaleFactor)
        }
    }
}
