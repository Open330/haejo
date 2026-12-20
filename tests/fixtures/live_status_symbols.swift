// Offscreen check that the panel's kept status images draw exactly like new ones (test only).
//
// tests/test_live_status_symbols.py builds this in a temporary folder like
// tests/test_live_panel_render.py: the part above "@@ main" is appended to a
// temporary copy of setup/LiveController.swift, the part below is main.swift
// after the stubs and Harness of tests/fixtures/live_controller_check.swift.
//
// Two panels run the same synthetic steps side by side. One keeps its status
// images as shipped. The other forgets them before every render, which is
// the old behaviour of a new image each time. After every step both are drawn
// into zeroed 2x bitmaps with cacheDisplay and the raw bytes must be equal,
// with the same size, accessibility and channel log. Cycles repeat a locked
// card cancelled, a final cancelled while processed and a held reply on the
// same controller, in light, after a live switch to dark, in dark, after live
// switches to the high contrast appearances where AppKit has them, after a
// live switch back to light and after the guard emptied the kept images.
//
// A live switch with no session event only checks parity: both panels still
// show the images of the last render. The next step's event makes the fresh
// panel's images anew, so that step compares kept images against images made
// under the new appearance. Each cycle starts with pin(), which resets the
// notice, caption and timings, so every light cycle draws like the first one.
//
// Nothing is ordered on screen, the activation policy is .prohibited, the
// clock never advances (no card arms), nothing is confirmed and stops go
// through LiveSession.stop(). The target pid is one no process can have.

// MARK: Companion (same file as LiveController)

extension LiveController {
    /// The real panel around an injected session. Never shown. With `fresh`
    /// every render first forgets the kept status images.
    func symbolsMount(_ session: LiveSession, fresh: Bool) -> LivePanelWindow {
        self.session = session
        session.onChange = { [weak self] in
            if fresh { self?.statusImages.removeAll() }
            self?.render()
        }
        let built = panel ?? makePanel()
        if fresh { statusImages.removeAll() }
        render()
        return built
    }

    var symbolsKept: Int { statusImages.count }
    var symbolsShown: (chip: NSImage?, notice: NSImage?) { (chipIcon.image, noticeIcon.image) }
    static var symbolsLimit: Int { statusImageLimit }

    /// What accessibility can read from the chip and the notice icon.
    var symbolsAccessibility: [String] {
        [chipView.accessibilityLabel() ?? "-", String(chipView.isAccessibilityElement()),
         String(chipIcon.isAccessibilityElement()), chipIcon.accessibilityLabel() ?? "-",
         chipIcon.image?.accessibilityDescription ?? "-",
         String(noticeIcon.isAccessibilityElement()), noticeIcon.accessibilityLabel() ?? "-",
         noticeIcon.image?.accessibilityDescription ?? "-", String(noticeIcon.isHiddenOrHasHiddenAncestor)]
    }

    /// Whether each icon shows the image kept for the session's current state,
    /// not merely an image both panels agree on. A key the size guard just
    /// emptied counts only when `evictable`; the icon must still be loaded.
    func symbolsMatchState(evictable: Bool) -> Bool {
        guard let session, let chipImage = chipIcon.image, let noticeImage = noticeIcon.image else { return false }
        let chip = Self.chipStyle(session, checkResult: Self.asksResultCheck(session))
        let noticeSymbol: String
        switch session.notice.tone {
        case .neutral: noticeSymbol = session.isBusy ? "ellipsis.circle" : "info.circle"
        case .success: noticeSymbol = "checkmark.circle"
        case .warning: noticeSymbol = "exclamationmark.triangle"
        }
        let keys: [(StatusSymbol, NSImage)] = [(.chip(symbol: chip.symbol, tone: chip.tone), chipImage),
                                               (.notice(symbol: noticeSymbol, tone: session.notice.tone), noticeImage)]
        return keys.allSatisfy { key, shown in statusImages[key].map { $0 === shown } ?? evictable }
    }

    /// Chip and notice keys are typed apart: the same symbol and the same
    /// tone name under the other role is another image.
    func symbolsSeparateRoles() -> (makes: Int, kept: Int) {
        var makes = 0
        let make = { () -> NSImage? in makes += 1; return NSImage(size: NSSize(width: 1, height: 1)) }
        statusImages.removeAll()
        _ = statusImage(.chip(symbol: "haejo.test.role", tone: .neutral), make: make)
        _ = statusImage(.notice(symbol: "haejo.test.role", tone: .neutral), make: make)
        _ = statusImage(.chip(symbol: "haejo.test.role", tone: .neutral), make: make)
        _ = statusImage(.notice(symbol: "haejo.test.role", tone: .neutral), make: make)
        _ = statusImage(.chip(symbol: "haejo.test.role", tone: .success), make: make)
        let kept = statusImages.count
        statusImages.removeAll()
        return (makes, kept)
    }

    /// A symbol that does not load, asked for twice: (image, times made, kept count).
    func symbolsMissing() -> (image: NSImage?, makes: Int, kept: Int) {
        var makes = 0
        var image: NSImage?
        let before = statusImages.count
        for _ in 0..<2 {
            image = statusImage(.notice(symbol: "haejo.test.missing", tone: .neutral)) {
                makes += 1
                return NSImage(systemSymbolName: "haejo.test.missing", accessibilityDescription: nil)
            }
        }
        return (image, makes, statusImages.count - before)
    }

    /// Asks for `count` distinct synthetic keys; the most ever kept at once.
    func symbolsFill(_ count: Int) -> Int {
        var most = 0
        for index in 0..<count {
            _ = statusImage(.chip(symbol: "haejo.test.\(index)", tone: .neutral)) { NSImage(size: NSSize(width: 1, height: 1)) }
            most = max(most, statusImages.count)
        }
        return most
    }
}

// @@ main

/// The view drawn into a zeroed 2x bitmap; its raw bytes, or empty Data on failure.
@MainActor func symbolsBitmap(_ view: NSView) -> Data {
    let rect = view.bounds
    let wide = Int(rect.width) * 2, high = Int(rect.height) * 2
    guard wide > 0, high > 0,
          let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: wide, pixelsHigh: high, bitsPerSample: 8,
                                     samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                     bytesPerRow: 0, bitsPerPixel: 0), let raw = rep.bitmapData else { return Data() }
    let count = rep.bytesPerRow * rep.pixelsHigh
    // Row padding is never drawn; zero it so equal drawings give equal bytes.
    raw.initialize(repeating: 0, count: count)
    rep.size = rect.size
    view.cacheDisplay(in: rect, to: rep)
    return Data(bytes: raw, count: count)
}

@MainActor final class SymbolsLane {
    let h: Harness
    let controller: LiveController
    let panel: LivePanelWindow
    let surface: NSView

    init(fresh: Bool) {
        let h = Harness()
        h.target = .success(LiveTarget(bundle: "com.example.Sheet", pid: pid_t(Int32.max), windowID: 77,
                                       frame: CGRect(x: 0, y: 0, width: 1200, height: 800), name: "Sheet"))
        let controller = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
        check(controller.symbolsKept == 0, "no image made before the first render")
        h.session.pin()
        let panel = controller.symbolsMount(h.session, fresh: fresh)
        self.h = h
        self.controller = controller
        self.panel = panel
        self.surface = panel.contentView!
    }

    func drawn() -> Data {
        surface.layoutSubtreeIfNeeded()
        surface.displayIfNeeded()
        return symbolsBitmap(surface)
    }
}

let symbolsSpoken = "두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마"
let symbolsOffer = reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "식비 금액",
                         amount: 50_000, previous: 18_000, row: 2, frames: true, number: 2)

@MainActor func symbolsListen(_ h: Harness) {
    h.session.pin(); h.session.pressBegan()
    h.speech.receive?(.listening); h.speech.receive?(.partial(symbolsSpoken))
}

@MainActor func symbolsFinal(_ h: Harness) {
    h.session.pressEnded(); h.speech.receive?(.final(symbolsSpoken))
}

/// One cycle: a locked card cancelled, a final cancelled while processed, a held reply.
let symbolsSteps: [(name: String, run: @MainActor (Harness) -> Void)] = [
    ("listening", symbolsListen), ("partial", { $0.speech.receive?(.partial("두 번째 줄 금액을")) }),
    ("thinking", symbolsFinal), ("confirm-locked", { $0.channel.reply(symbolsOffer) }),
    ("cancel-card", { $0.session.stop() }),
    ("listening", symbolsListen), ("thinking", symbolsFinal), ("cancel-thinking", { $0.session.stop() }),
    ("listening", symbolsListen), ("thinking", symbolsFinal),
    ("held", { $0.channel.reply(reply("held", reason: "rows_ambiguous")) }),
]

@MainActor func symbolsExpect(_ name: String, _ h: Harness) {
    let s = h.session
    switch name {
    case "confirm-locked": check(s.phase == .confirming && s.card != nil && !s.cardArmed, "card locked")
    case "cancel-card", "cancel-thinking":
        check(s.notice == .stopped && s.card == nil && h.channel.log.last == "cancel", "\(name): cancelled at once")
    case "held": check(s.notice == .held("rows_ambiguous") && !s.isBusy, "held: refused safely")
    case "thinking": check(s.phase == .thinking, "thinking")
    default: check(s.phase == .listening, "\(name): listening")
    }
}

enum SymbolsLook { case light, dark, other }

struct SymbolsRound {
    let appearance: NSAppearance
    let look: SymbolsLook
    let switched: Bool
    let reuse: Bool
    let label: String
}

@MainActor func symbolsRun() -> Int32 {
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)
    let aqua = NSAppearance(named: .aqua)!, dark = NSAppearance(named: .darkAqua)!
    let kept = SymbolsLane(fresh: false), fresh = SymbolsLane(fresh: true)
    var compared = 0, reused = 0, contrastRounds = 0
    var firstImages: [Int: (chip: NSImage?, notice: NSImage?)] = [:]
    // One cycle of light drawings, the reference for later light and dark rounds.
    var lightDrawings: [Int: Data] = [:]
    var seen = Set<ObjectIdentifier>()
    var keptBeforeGuard = 0

    @discardableResult func compare(_ label: String, _ appearance: NSAppearance) -> Data {
        let a = kept.drawn(), b = fresh.drawn()
        check(!a.isEmpty && !b.isEmpty, "\(label): both panels drawn")
        check(a == b, "\(label): kept images draw exactly like new ones")
        check(kept.controller.symbolsAccessibility == fresh.controller.symbolsAccessibility, "\(label): accessibility")
        check(kept.surface.bounds == fresh.surface.bounds && kept.surface.bounds.width > 0, "\(label): panel size")
        check(kept.surface.effectiveAppearance.name == appearance.name
              && fresh.surface.effectiveAppearance.name == appearance.name, "\(label): appearance in effect")
        compared += 1
        return a
    }
    func setAppearance(_ appearance: NSAppearance) {
        kept.panel.appearance = appearance; fresh.panel.appearance = appearance
    }

    var rounds = [
        SymbolsRound(appearance: aqua, look: .light, switched: false, reuse: false, label: "light-first"),
        SymbolsRound(appearance: aqua, look: .light, switched: false, reuse: true, label: "light"),
        SymbolsRound(appearance: dark, look: .dark, switched: true, reuse: true, label: "dark-switch"),
        SymbolsRound(appearance: dark, look: .dark, switched: false, reuse: true, label: "dark"),
    ]
    // Only where AppKit offers them by name; their system colours may differ from light and dark.
    for (name, label) in [(NSAppearance.Name.accessibilityHighContrastAqua, "contrast-light"),
                          (NSAppearance.Name.accessibilityHighContrastDarkAqua, "contrast-dark")] {
        if let appearance = NSAppearance(named: name) {
            rounds.append(SymbolsRound(appearance: appearance, look: .other, switched: true, reuse: true, label: label))
            contrastRounds += 1
        }
    }
    rounds += [
        SymbolsRound(appearance: aqua, look: .light, switched: true, reuse: true, label: "light-again"),
        SymbolsRound(appearance: aqua, look: .light, switched: false, reuse: false, label: "after-guard"),
    ]

    setAppearance(aqua)
    compare("mounted", aqua)
    for (round, plan) in rounds.enumerated() {
        if plan.label == "after-guard" {
            // Every image shown was kept once; renders inside a step may add a few more, all fixed symbols.
            keptBeforeGuard = kept.controller.symbolsKept
            check(keptBeforeGuard >= seen.count && keptBeforeGuard <= 16, "only the fixed status images are kept")
            check(kept.controller.symbolsFill(3 * LiveController.symbolsLimit) <= LiveController.symbolsLimit,
                  "kept images stay within the limit")
        }
        if plan.switched {
            setAppearance(plan.appearance)
            compare("\(plan.label): live switch, no event (parity only)", plan.appearance)
        }
        for (index, step) in symbolsSteps.enumerated() {
            step.run(kept.h); step.run(fresh.h)
            symbolsExpect(step.name, kept.h); symbolsExpect(step.name, fresh.h)
            let drawing = compare("\(plan.label) \(step.name)", plan.appearance)
            switch plan.look {
            case .light:
                if round == 0 { lightDrawings[index] = drawing }
                else { check(lightDrawings[index] == drawing, "\(plan.label) \(step.name): same light drawing") }
            case .dark: check(lightDrawings[index] != drawing, "\(step.name): dark differs from light")
            case .other: break
            }
            let shown = kept.controller.symbolsShown
            check(shown.chip != nil && shown.notice != nil, "\(step.name): both images loaded")
            let evictable = plan.label == "after-guard"
            check(kept.controller.symbolsMatchState(evictable: evictable)
                  && fresh.controller.symbolsMatchState(evictable: false), "\(plan.label) \(step.name): icons match state")
            if round == 0 { firstImages[index] = shown }
            if plan.label != "after-guard" {
                for image in [shown.chip, shown.notice].compactMap({ $0 }) { seen.insert(ObjectIdentifier(image)) }
            }
            if plan.reuse {
                check(shown.chip === firstImages[index]?.chip && shown.notice === firstImages[index]?.notice,
                      "\(plan.label) \(step.name): same image instances reused")
                reused += 1
            }
            // The baseline lane forgets before every render, so it never keeps more than this render made.
            check(fresh.controller.symbolsKept <= 2, "\(step.name): baseline lane starts from nothing")
        }
    }
    check(kept.h.channel.log == fresh.h.channel.log, "same channel log")
    check(!kept.h.channel.log.contains { $0.hasPrefix("confirm") }, "nothing confirmed")
    let missing = kept.controller.symbolsMissing()
    check(missing.image == nil && missing.makes == 2 && missing.kept == 0, "a symbol that does not load is not kept")
    let roles = kept.controller.symbolsSeparateRoles()
    check(roles.makes == 3 && roles.kept == 3, "chip and notice keys are separate, tone is part of the key")
    check(!app.windows.contains(where: \.isVisible) && app.activationPolicy() == .prohibited, "offscreen and prohibited")
    kept.controller.close(); fresh.controller.close()
    print("compared \(compared) reused \(reused) contrast \(contrastRounds) distinct shown \(seen.count) "
          + "kept \(keptBeforeGuard) failures \(failures)")
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { symbolsRun() })
