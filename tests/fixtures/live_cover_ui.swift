// Headless checks of the menu side of window protection: Haejo's own ring and
// badges are gone before a confirm token leaves, the panel's avoidance focus
// stays through the result, a scroll final drops its preview, a scroll card
// keeps its area (and centre square) as focus even when its ring is refused,
// and panel placement falls back to the centre square on short screens.
// Compiled after the stubs of live_controller_check.swift (up to its run())
// with the real LiveController.swift. Nothing here draws, opens a window,
// reads the window server, launches a process or touches the microphone.

let coverToken = String(repeating: "ef", count: 16)

/// Sees the overlay at the moment the confirm token is handed to the channel.
@MainActor final class ConfirmProbe {
    var ringUpAtConfirm: Bool?
    var clearsAtConfirm: Int?
    var confirmsSeen = 0
    func install(_ h: Harness) {
        // The stub channel hands `replyInConfirm` to its last callback inside confirm(token:).
        h.channel.replies.append { [unowned self, unowned h] _ in
            self.confirmsSeen += 1
            self.ringUpAtConfirm = h.overlay.isShowing
            self.clearsAtConfirm = h.overlay.clears
        }
        h.channel.replyInConfirm = reply("preview")
    }
}

func scrollCard(area: CGRect = CGRect(x: 100, y: 80, width: 1000, height: 600), direction: String = "down",
                from: Int = 420, to: Int = 520) -> LiveReply {
    var made = LiveReply(state: "confirm", reason: "awaiting_scroll_confirmation", kind: "scroll", token: coverToken,
                         label: nil, amount: nil, previous: nil, row: nil,
                         windowFrame: CGRect(x: 0, y: 0, width: 1200, height: 800), targetFrame: area, number: nil)
    made.direction = direction; made.scrollFrom = from; made.scrollTo = to
    return made
}

func scrollVerified() -> LiveReply {
    var made = reply("verified", reason: "scroll_matched", kind: "scroll")
    made.direction = "down"; made.scrollFrom = 420; made.scrollTo = 520
    return made
}

@MainActor func typedScrollCard(_ h: Harness, refused: Bool = false, area: CGRect = CGRect(x: 100, y: 80, width: 1000, height: 600)) {
    h.overlay.refuses = refused
    h.session.pin()
    h.session.submit("아래로 조금 스크롤해 줘")
    h.channel.reply(scrollCard(area: area))
}

@MainActor func coverRun() -> Int32 {
    let area = CGRect(x: 10, y: 10, width: 100, height: 20)   // the stub reply's target frame

    // 1. Money card: the ring goes before the token, the focus stays.
    let m = Harness()
    m.card()
    check(m.overlay.isShowing && m.session.focus == area, "card ring up and focused")
    m.advance(1)
    let probe = ConfirmProbe()
    let clearsBefore = m.overlay.clears
    probe.install(m)
    m.session.confirm(byPointer: true)
    check(probe.confirmsSeen == 1 && probe.ringUpAtConfirm == false, "no Haejo ring when the token leaves")
    check((probe.clearsAtConfirm ?? 0) > clearsBefore, "cleared before confirm, not after")
    check(m.session.phase == .working && m.session.focus == area, "focus kept through .working")
    check(m.session.essential == nil, "no centre square for a money target")
    m.advance(10)
    check(m.session.focus == area && !m.overlay.isShowing, "focus kept while waiting, nothing ringed")
    // Verified with the place named: ringed again only through the overlay's own check; focus as it was.
    let shows = m.overlay.shown.count
    m.channel.reply(reply("verified", reason: "matched", kind: "set_amount", frames: true, number: 3), from: 0)
    check(m.session.notice == .verified && m.overlay.shown.count == shows + 1 && m.overlay.finals.last == true,
          "verified place ringed again")
    check(m.session.focus == area, "focus unchanged by the readback")
    // Verified without a place: nothing ringed, nothing claimed.
    let bare = Harness()
    bare.sent()
    let bareShows = bare.overlay.shown.count
    bare.channel.reply(reply("verified", reason: "matched", kind: "set_amount"))
    check(bare.session.notice == .verified && bare.overlay.shown.count == bareShows && !bare.overlay.isShowing,
          "verified without a place draws nothing")
    // A refused re-ring leaves the verified notice and the focus alone.
    let refusedAfter = Harness()
    refusedAfter.sent()
    refusedAfter.overlay.refuses = true
    refusedAfter.channel.reply(reply("verified", reason: "matched", kind: "set_amount", frames: true))
    check(refusedAfter.session.notice == .verified && !refusedAfter.overlay.isShowing && refusedAfter.session.focus == area,
          "refused re-ring: no ring, focus kept")
    // Dispatched and late or stale readbacks never ring.
    let dispatched = Harness()
    dispatched.sent()
    let dShows = dispatched.overlay.shown.count
    dispatched.channel.reply(reply("dispatched", reason: "dispatched", kind: "set_amount", frames: true))
    check(dispatched.overlay.shown.count == dShows && dispatched.session.notice == .dispatched, "dispatched draws nothing")
    let late = Harness()
    late.sent()
    late.session.stop()
    let lShows = late.overlay.shown.count
    late.channel.reply(reply("verified", reason: "matched", kind: "set_amount", frames: true), from: 0)
    check(late.overlay.shown.count == lShows && late.session.notice == .uncertain, "late readback never rings")
    var stale = reply("verified", reason: "matched", kind: "set_amount", frames: true)
    stale.scrollTo = 520
    let staleH = Harness()
    staleH.sent()
    let sShows = staleH.overlay.shown.count
    staleH.channel.reply(stale)
    check(staleH.overlay.shown.count == sShows && staleH.session.notice == .unknown, "readback with stray fields never rings")

    // 2. No click, nothing sent, ring untouched.
    let noClicks: [(String, @MainActor (Harness) -> Void)] = [
        ("before arming", { $0.session.confirm(byPointer: true) }),
        ("not by pointer", { $0.advance(1); $0.session.confirm(byPointer: false) }),
        ("expired", { $0.advance(LiveSession.cardLifetime + 1); $0.session.confirm(byPointer: true) }),
    ]
    for (name, act) in noClicks {
        let h = Harness()
        h.card()
        act(h)
        check(!h.channel.log.contains { $0.hasPrefix("confirm") }, "\(name): nothing sent")
    }

    // 3. A scroll final drops its preview even for the same words; other finals keep theirs.
    let sp = Harness()
    sp.session.pin(); sp.session.pressBegan(); sp.speech.receive?(.listening)
    sp.speech.receive?(.partial("아래로 조금 스크롤해 줘"))
    sp.channel.reply(reply("preview", label: "금액", amount: 1, frames: true, number: 2))
    check(sp.overlay.isShowing && sp.session.preview != nil, "preview up while speaking")
    let spClears = sp.overlay.clears
    sp.session.pressEnded()
    sp.speech.receive?(.final("아래로 조금 스크롤해 줘"))
    check(!sp.overlay.isShowing && sp.session.preview == nil && sp.overlay.clears > spClears, "scroll final clears ring and preview")
    let same = Harness()
    same.session.pin(); same.session.pressBegan(); same.speech.receive?(.listening)
    same.speech.receive?(.partial(Harness.spoken))
    same.channel.reply(reply("preview", label: "금액", amount: 15000, previous: 12000, row: 3, frames: true, number: 3))
    same.session.pressEnded()
    same.speech.receive?(.final(Harness.spoken))
    check(same.overlay.isShowing && same.session.preview != nil, "same non-scroll words keep their preview (R2)")

    // 4. Scroll card: focus and centre square kept even when the ring is refused.
    let big = CGRect(x: 100, y: 80, width: 1000, height: 600)
    let core = CGRect(x: 576, y: 356, width: 48, height: 48)
    let refused = Harness()
    typedScrollCard(refused, refused: true)
    check(refused.session.card?.scroll != nil && refused.session.phase == .confirming, "scroll card stays when its ring is refused")
    check(refused.session.focus == big && refused.session.essential == core, "area and centre square kept: \(String(describing: refused.session.essential))")
    refused.advance(1)
    refused.session.confirm(byPointer: true)
    check(refused.session.phase == .working && refused.session.focus == big && refused.session.essential == core,
          "kept through .working")
    refused.channel.reply(scrollVerified())
    check(refused.session.focus == big && refused.session.essential == core, "kept after the result")
    refused.session.submit("아래로 조금 스크롤해 줘")
    check(refused.session.phase == .thinking && refused.session.essential == core, "kept through the next .thinking")
    refused.session.stop()
    check(refused.session.focus == nil && refused.session.essential == nil, "stop drops both")
    let shown = Harness()
    typedScrollCard(shown)
    check(shown.overlay.isShowing && shown.session.essential == core, "ringed scroll area has its square too")
    shown.session.pin()
    check(shown.session.focus == nil && shown.session.essential == nil, "re-pin drops both")
    let small = Harness()
    typedScrollCard(small, area: CGRect(x: 200, y: 200, width: 30, height: 120))
    check(small.session.essential == CGRect(x: 200, y: 245, width: 30, height: 30), "small area: square as large as it fits")
    let moneyRefused = Harness()
    moneyRefused.overlay.refuses = true
    moneyRefused.card()
    check(moneyRefused.session.card != nil && moneyRefused.session.focus == nil && moneyRefused.session.essential == nil,
          "money card keeps R2: refused ring, card stays, no focus")
    let located = Harness()
    located.session.pin()
    located.session.submit("식비 금액 어디야?")
    located.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비 금액", frames: true))
    check(located.session.focus == area && located.session.essential == nil, "located place: no centre square")

    // 5. Placement: whole place first, centre square only when that is impossible.
    let screen = CGRect(x: 0, y: 0, width: 1440, height: 700)
    let panel = CGSize(width: 560, height: 300)
    let scrollArea = CGRect(x: 100, y: 20, width: 1240, height: 520)        // Cocoa, most of a short screen
    let square = LivePanelPlacement.scrollCore(of: scrollArea)!
    let old = LivePanelPlacement.origin(size: panel, visible: screen, avoid: scrollArea)
    check(CGRect(origin: old, size: panel).intersects(square), "700 pt: avoiding the whole area alone covers the centre")
    let new = LivePanelPlacement.origin(size: panel, visible: screen, avoid: scrollArea, essential: square)
    let placed = CGRect(origin: new, size: panel)
    check(screen.contains(placed) && !placed.intersects(square.insetBy(dx: -LivePanelPlacement.ringMargin,
                                                                       dy: -LivePanelPlacement.ringMargin)),
          "700 pt: the panel keeps clear of the centre square \(placed)")
    for height in [560.0, 620.0, 760.0, 900.0] as [CGFloat] {
        let s = CGRect(x: 0, y: 0, width: 1440, height: height)
        let a = CGRect(x: 80, y: 30, width: 1280, height: height - 80)
        let q = LivePanelPlacement.scrollCore(of: a)!
        let p = CGRect(origin: LivePanelPlacement.origin(size: panel, visible: s, avoid: a, essential: q), size: panel)
        check(s.contains(p), "\(height) pt: panel on screen")
        if !p.intersects(q) { continue }
        // Only when no candidate can clear the square: then bottom-centred, as before.
        check(p.origin == LivePanelPlacement.origin(size: panel, visible: s), "\(height) pt: fallback bottom")
    }
    // Same as before whenever there is no square or the whole place can be avoided.
    var differences = 0
    var generator = SystemRandomNumberGenerator()
    for _ in 0..<5000 {
        let s = CGRect(x: 0, y: 0, width: CGFloat.random(in: 800...2560, using: &generator),
                       height: CGFloat.random(in: 500...1440, using: &generator))
        let size = CGSize(width: CGFloat.random(in: 360...560, using: &generator),
                          height: CGFloat.random(in: 120...420, using: &generator))
        let a = CGRect(x: CGFloat.random(in: 0...s.width - 20, using: &generator),
                       y: CGFloat.random(in: 0...s.height - 20, using: &generator),
                       width: CGFloat.random(in: 4...800, using: &generator), height: CGFloat.random(in: 4...600, using: &generator))
        let before = LivePanelPlacement.origin(size: size, visible: s, avoid: a)
        if LivePanelPlacement.origin(size: size, visible: s, avoid: a, essential: nil) != before { differences += 1 }
        let keepOut = a.insetBy(dx: -LivePanelPlacement.ringMargin, dy: -LivePanelPlacement.ringMargin)
        if !CGRect(origin: before, size: size).intersects(keepOut), s.contains(CGRect(origin: before, size: size)),
           LivePanelPlacement.origin(size: size, visible: s, avoid: a, essential: LivePanelPlacement.scrollCore(of: a)) != before {
            differences += 1
        }
    }
    check(differences == 0, "unchanged placement when not needed: \(differences) differences")
    check(LivePanelPlacement.scrollCore(of: .null) == nil && LivePanelPlacement.scrollCore(of: CGRect(x: 0, y: 0, width: 0, height: 10)) == nil,
          "no square for an empty area")

    // 6. Words: the covered scroll names both possible covers and what to do.
    let covered = LiveNotice.held("scroll_area_covered").text
    check(covered.contains("다른 창") && covered.contains("Haejo 패널") && covered.contains("직접 스크롤")
          && !covered.contains("다시 말해"), "covered scroll text: \(covered)")

    if failures == 0 { print("live-cover-ui-pass") }
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { coverRun() })
