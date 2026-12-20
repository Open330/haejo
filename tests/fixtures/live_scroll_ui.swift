// Headless checks of the menu side of a Live vertical scroll: the typed card,
// its exact match to the local scroll final, the voice veto, and results that
// never read as success unless they are the pressed scroll's own readback.
// Compiled after the stubs of live_controller_check.swift (up to its run())
// with the real LiveController.swift. Nothing here draws, opens a window,
// reads the window server, launches a process or touches the microphone.
//
//   --grammar   reads one phrase per line on stdin and prints the local
//               scroll direction (or "-") per line, for the Python parity test.

let scrollToken = String(repeating: "cd", count: 16)

func scrollReply(_ state: String = "confirm", reason: String = LiveCard.scrollReason, kind: String? = "scroll",
                 token: String? = scrollToken, direction: String? = "down", from: Int? = 420, to: Int? = 520,
                 frames: Bool = true, label: String? = nil, amount: Int? = nil, previous: Int? = nil, row: Int? = nil,
                 number: Int? = nil, reference: String? = nil) -> LiveReply {
    var made = reply(state, reason: reason, kind: kind, token: token, label: label, amount: amount, previous: previous,
                     row: row, frames: frames, number: number, reference: reference)
    made.direction = direction
    made.scrollFrom = from
    made.scrollTo = to
    return made
}

/// The verified frame of the contract: kind, reason, direction and positions only.
func scrollVerified(direction: String? = "down", from: Int? = 420, to: Int? = 520, kind: String? = "scroll",
                    reason: String = "scroll_matched") -> LiveReply {
    scrollReply("verified", reason: reason, kind: kind, token: nil, direction: direction, from: from, to: to, frames: false)
}

/// A bare refusal frame: epoch, state, kind?, reason.
func scrollBare(_ state: String, _ reason: String, kind: String? = "scroll") -> LiveReply {
    scrollReply(state, reason: reason, kind: kind, token: nil, direction: nil, from: nil, to: nil, frames: false)
}

@MainActor func typedScroll(_ text: String = "아래로 조금 스크롤해 줘", card: LiveReply? = scrollReply()) -> Harness {
    let h = Harness()
    h.session.pin()
    h.session.submit(text)
    if let card { h.channel.reply(card) }
    return h
}

@MainActor func spokenScroll(_ partials: [String], _ final: String, card: LiveReply = scrollReply()) -> Harness {
    let h = Harness()
    h.session.pin()
    h.session.pressBegan()
    h.speech.receive?(.listening)
    for text in partials { h.speech.receive?(.partial(text)) }
    h.speech.receive?(.final(final))
    h.channel.reply(card)
    return h
}

@MainActor func pressed(_ h: Harness) {
    h.advance(1)
    h.session.confirm(byPointer: true)
}

@MainActor func confirms(_ h: Harness) -> Int { h.channel.log.filter { $0.hasPrefix("confirm ") }.count }

@MainActor func noCard(_ h: Harness, _ notice: LiveNotice, _ name: String, line: Int = #line) {
    check(h.session.card == nil && h.session.phase != .confirming && h.session.notice == notice && confirms(h) == 0,
          "\(name): \(h.session.notice)", line: line)
}

@MainActor func scrollRun() -> Int32 {
    if CommandLine.arguments.contains("--grammar") {
        while let line = readLine(strippingNewline: true) {
            print(LiveScrollGrammar.direction(of: line)?.rawValue ?? "-")
        }
        return 0
    }

    // Positions and their target rule.
    check(LiveScrollPlan.percent(0) == "0%" && LiveScrollPlan.percent(1000) == "100%", "percent ends")
    check(LiveScrollPlan.percent(420) == "42%" && LiveScrollPlan.percent(425) == "42.5%", "percent decimal only if needed")
    check(LiveScrollPlan.percent(5) == "0.5%" && LiveScrollPlan.percent(999) == "99.9%", "percent small and large")
    check(LiveScrollPlan.target(.top, from: 420) == 0 && LiveScrollPlan.target(.bottom, from: 420) == 1000, "ends")
    check(LiveScrollPlan.target(.down, from: 420) == 520 && LiveScrollPlan.target(.up, from: 420) == 320, "step 100")
    check(LiveScrollPlan.target(.down, from: 950) == 1000 && LiveScrollPlan.target(.up, from: 50) == 0, "step clamped")
    check(LiveScrollPlan.target(.top, from: 0) == nil && LiveScrollPlan.target(.up, from: 0) == nil, "no-op at top")
    check(LiveScrollPlan.target(.bottom, from: 1000) == nil && LiveScrollPlan.target(.down, from: 1000) == nil, "no-op at bottom")
    check(LiveScrollPlan.target(.down, from: -1) == nil && LiveScrollPlan.target(.up, from: 1001) == nil, "range")

    // The card: exactly the scroll keys, never a field, amount or row.
    func scrollCard(_ made: LiveReply, bundle: String = "com.apple.Safari") -> LiveCard? {
        LiveCard(made, now: 0, targetBundle: bundle)
    }
    let good = scrollCard(scrollReply())
    check(good?.kind == "scroll" && good?.scroll == LiveScrollPlan(direction: "down", from: 420, to: 520), "scroll card")
    check(good?.amount == nil && good?.label == nil && good?.previous == nil && good?.row == nil, "no money in a scroll card")
    check(good?.title == "스크롤 확인" && good?.buttonTitle == "스크롤하기", "scroll card words")
    check(good?.change == "현재 42%  →  변경 52%", "current to planned position: \(good?.change ?? "-")")
    check(good?.subject == "아래로 조금 · 이 창의 세로 스크롤 영역", "subject names the way: \(good?.subject ?? "-")")
    check(good?.spokenChange == "세로 스크롤 위치를 42%에서 52%로 옮깁니다", "VoiceOver change")
    // The note keeps every approval rule and names the whole lifetime once; the
    // lock line counts what is left, so the note never sets a deadline of its own.
    check(good.map { $0.note.contains("승인 시간은 \(Int(LiveSession.cardLifetime))초예요") && $0.note.contains("마우스로 직접")
                     && $0.note.contains("음성·키보드로는 실행되지 않아요") && !$0.note.contains("뒤 만료") } == true,
          "scroll note keeps the approval rules")
    check(LiveCard.lockLine(armed: true, remaining: 9).hasPrefix("9초 남음") && good.map { !$0.note.contains("남음") } == true,
          "countdown in the lock line only")
    for text in [good?.title, good?.change, good?.subject, good?.note, good?.buttonTitle] {
        check(text.map { !$0.contains("페이지") && !$0.contains("원") && !$0.contains("금액") } == true,
              "no page or money words: \(text ?? "-")")
    }
    check(scrollCard(scrollReply(from: 425, to: 525))?.change == "현재 42.5%  →  변경 52.5%", "one decimal")
    check(scrollCard(scrollReply(direction: "top", from: 420, to: 0))?.scroll?.direction == .top, "top card")
    check(scrollCard(scrollReply(direction: "bottom", from: 0, to: 1000))?.change == "현재 0%  →  변경 100%", "bottom card")
    check(scrollCard(scrollReply(direction: "up", from: 50, to: 0)) != nil, "up clamps to 0")
    check(scrollCard(scrollReply(), bundle: "com.example.Sheet") != nil, "not limited to one app here; the helper decides")
    let refusedCards: [(String, LiveReply)] = [
        ("no-op top", scrollReply(direction: "top", from: 0, to: 0)),
        ("no-op bottom", scrollReply(direction: "bottom", from: 1000, to: 1000)),
        ("no-op up", scrollReply(direction: "up", from: 0, to: 0)),
        ("wrong to", scrollReply(to: 530)),
        ("page jump", scrollReply(to: 920)),
        ("top elsewhere", scrollReply(direction: "top", from: 420, to: 100)),
        ("unknown direction", scrollReply(direction: "left")),
        ("upper direction", scrollReply(direction: "DOWN")),
        ("no direction", scrollReply(direction: nil)),
        ("no from", scrollReply(from: nil)),
        ("no to", scrollReply(to: nil)),
        ("from below range", scrollReply(direction: "top", from: -1, to: 0)),
        ("to above range", scrollReply(direction: "bottom", from: 900, to: 1001)),
        ("money reason", scrollReply(reason: "awaiting_confirmation")),
        ("flow reason", scrollReply(reason: "awaiting_flow_confirmation")),
        ("label", scrollReply(label: "금액")),
        ("amount", scrollReply(amount: 520)),
        ("previous", scrollReply(previous: 420)),
        ("row", scrollReply(row: 3)),
        ("number", scrollReply(number: 1)),
        ("reference", scrollReply(reference: digest)),
        ("no frames", scrollReply(frames: false)),
        ("bad token", scrollReply(token: scrollToken.uppercased())),
        ("no token", scrollReply(token: nil)),
        ("not confirm", scrollReply("preview")),
        ("kind missing", scrollReply(kind: nil)),
        ("money kind with scroll fields", scrollReply(kind: "set_amount", label: "금액", amount: 15000, previous: 12000)),
        ("money reason and kind with direction", scrollReply(reason: "awaiting_confirmation", kind: "set_amount",
                                                             label: "금액", amount: 15000, previous: 12000)),
    ]
    for (name, made) in refusedCards { check(scrollCard(made) == nil, "card refused: \(name)") }
    var oneField = reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                         amount: 15000, previous: 12000)
    check(scrollCard(oneField)?.amount == 15000 && scrollCard(oneField)?.scroll == nil, "money card unchanged")
    oneField.scrollTo = 520
    check(scrollCard(oneField) == nil, "a money card with any scroll field is refused")

    // The grammar: exact forms only, no looser than haejo/live_intent.py.
    let grammar: [(String, LiveScrollPlan.Direction?)] = [
        ("맨 위로 스크롤해 줘", .top), ("맨위로스크롤해줘", .top), (" 맨  아래로 가 주세요. ", .bottom),
        ("조금 아래로 스크롤해 주세요", .down), ("위로 조금 스크롤해줘", .up), ("Scroll To The Top", .top),
        ("scroll down a little.", .down), ("맨 위로 스크롤해 줘?", nil), ("맨 위로 스크롤해 줘!", nil),
        ("맨 위로\t스크롤해 줘", nil), ("위로 스크롤해 줘", nil), ("아래로 많이 스크롤해 줘", nil),
        ("맨 위로 스크롤하지 마", nil), ("조금 위로 가 줘", nil), ("맨 위로 스크롤해 줘..", nil),
        ("3번째 줄 금액 15000원으로 바꿔 줘", nil), ("검색창 어디야?", nil), ("", nil),
    ]
    for (text, want) in grammar { check(LiveScrollGrammar.direction(of: text) == want, "grammar \(text.debugDescription)") }

    // Typed: card only for the same exact scroll; click only, armed after 0.6 s.
    let t = typedScroll()
    check(t.channel.log.last == "final 아래로 조금 스크롤해 줘", "typed final handed over as typed")
    check(t.session.phase == .confirming && t.session.card?.scroll?.direction == .down, "typed scroll card shown")
    check(t.session.notice == .confirm("scroll") && t.session.notice.text.contains("방향과 위치"), "scroll confirm notice")
    check(t.overlay.shown.count == 1 && t.overlay.shown.first?.2 == nil, "area ring without a number badge")
    t.session.confirm(byPointer: true)
    check(confirms(t) == 0 && t.session.phase == .confirming, "locked before 0.6 s")
    t.advance(1)
    t.session.confirm(byPointer: false)
    check(confirms(t) == 0, "never by keyboard or voice")
    t.session.confirm(byPointer: true)
    check(t.channel.log.last == "confirm \(scrollToken)" && t.session.phase == .working, "pointer click sends once")
    t.session.confirm(byPointer: true)
    check(confirms(t) == 1, "at most one")
    t.channel.reply(scrollVerified())
    let plan = LiveScrollPlan(direction: "down", from: 420, to: 520)!
    check(t.session.notice == .scrollVerified(plan) && t.session.notice.tone == .success, "exact readback verifies")
    check(t.session.notice.text.contains("52%") && t.session.notice.text.contains("아래로 조금"), "verified names result")
    t.session.pin()
    check(t.session.notice == .ready, "a verified scroll leaves nothing unresolved")

    // Every other result of a pressed scroll: unverified, never success, kept until a new directive or Stop.
    let unverified: [(String, LiveReply)] = [
        ("wrong to", scrollVerified(to: 530)), ("wrong from", scrollVerified(from: 410)),
        ("wrong direction", scrollVerified(direction: "up", to: 320)), ("other reason", scrollVerified(reason: "ok")),
        ("money kind", scrollVerified(kind: "set_amount")), ("no kind", scrollVerified(kind: nil)),
        ("no positions", scrollVerified(from: nil, to: nil)),
        ("money fields", scrollReply("verified", reason: "scroll_matched", token: nil, frames: false, label: "금액", amount: 520)),
        ("dispatched", scrollBare("dispatched", "dispatched")), ("unknown", scrollBare("unknown", "dispatch_unknown")),
        ("error", scrollBare("error", "internal_error")), ("held", scrollBare("held", "scroll_area_covered")),
        ("user stop", scrollBare("stopped", "user_stop", kind: nil)), ("runtime stop", scrollBare("stopped", "stopped", kind: nil)),
    ]
    for (name, result) in unverified {
        let u = typedScroll()
        pressed(u)
        u.channel.reply(result)
        check(u.session.notice == .scrollUnverified && u.session.notice.tone == .warning, "\(name) is unverified: \(u.session.notice)")
        check(!u.session.isBusy && u.session.phase == .finished, "\(name) ends the directive")
        u.session.pin()
        check(u.session.notice == .scrollUnverified, "\(name) stays flagged after re-pin")
    }
    // Late, interrupted or timed out after the click: uncertain, and a late readback changes nothing.
    let interrupts: [(String, @MainActor (Harness) -> Void)] = [
        ("stop", { $0.session.stop() }), ("takeover", { $0.session.externalTakeover() }),
        ("stop-all", { $0.session.runtimeStopAll() }), ("timeout", { $0.advance(LiveSession.resultDeadline + 1) }),
    ]
    for (name, interrupt) in interrupts {
        let late = typedScroll()
        pressed(late)
        interrupt(late)
        check(late.session.notice == .uncertain && late.session.notice.tone == .warning, "\(name) after click is uncertain")
        late.channel.reply(scrollVerified(), from: 0)
        check(late.session.notice == .uncertain && late.session.notice.tone != .success, "late readback after \(name) ignored")
    }
    // Before the click: nothing is sent, ever.
    let stopped = typedScroll()
    stopped.session.stop()
    stopped.advance(1); stopped.session.confirm(byPointer: true)
    noCard(stopped, .stopped, "stop before click")
    let expired = typedScroll()
    expired.advance(LiveSession.cardLifetime + 1)
    expired.session.confirm(byPointer: true)
    noCard(expired, .expired, "card expiry")
    let edited = typedScroll()
    edited.advance(1); edited.session.textEdited(); edited.session.confirm(byPointer: true)
    noCard(edited, .editing, "typing voids the card")
    let early = typedScroll()
    early.channel.reply(scrollVerified())
    noCard(early, .protocolError, "a readback before any click")

    // A scroll final shows only its own scroll card; nothing else shows a scroll card.
    let crossed: [(String, String, LiveReply)] = [
        ("other direction", "아래로 조금 스크롤해 줘", scrollReply(direction: "up", from: 420, to: 320)),
        ("other extent", "아래로 조금 스크롤해 줘", scrollReply(direction: "bottom", from: 420, to: 1000)),
        ("money card for scroll", "맨 위로 스크롤해 줘",
         reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 15000,
               previous: 12000, row: 3, frames: true)),
        ("flow card for scroll", "맨 위로 스크롤해 줘",
         reply("confirm", reason: "awaiting_flow_confirmation", kind: "flow", token: token, label: "월말 정산 Flow · 금액",
               amount: 15000, previous: 12000, frames: true)),
        ("scroll card for money", Harness.spoken, scrollReply()),
        ("scroll card for locate", "검색창 어디야?", scrollReply()),
        ("scroll card for a held form", "아래로 스크롤해 줘", scrollReply()),
        ("scroll card for a question", "아래로 조금 스크롤해 줘?", scrollReply()),
        ("scroll card for a negation", "아래로 조금 스크롤하지 마", scrollReply()),
        ("located for scroll", "맨 위로 스크롤해 줘",
         reply("located", reason: "found", kind: "locate", frames: true)),
    ]
    for (name, text, answer) in crossed {
        noCard(typedScroll(text, card: answer), .protocolError, name)
    }
    // Held scroll refusals: specific, actionable, and at an end not a warning.
    for (reason, words) in [("scroll_unit_required", "얼마나"), ("scroll_not_supported", "쓸 수 없어요"),
                            ("scroll_area_none", "직접 스크롤"), ("scroll_area_ambiguous", "여러 개"),
                            ("scroll_area_nested", "여러 개"), ("scroll_area_covered", "Haejo 패널"),
                            ("scroll_area_not_front", "맨 앞"), ("scroll_area_unreadable", "읽지 못해"),
                            ("scroll_area_incomplete", "읽지 못해"), ("scroll_incomplete", "읽지 못해"),
                            ("already_at_top", "이미 맨 위"), ("already_at_bottom", "이미 맨 아래")] {
        let held = typedScroll("맨 위로 스크롤해 줘", card: scrollBare("held", reason))
        check(held.session.notice == .held(reason) && held.session.notice.text.contains(words),
              "held \(reason): \(held.session.notice.text)")
        check(held.session.notice.tone == (reason.hasPrefix("already_") ? .neutral : .warning), "\(reason) tone")
        check(held.session.card == nil && confirms(held) == 0, "\(reason) sends nothing")
        // A scroll final is never helped as a location question.
        let asLocate = typedScroll("맨 위로 스크롤해 줘", card: scrollBare("held", reason, kind: "locate"))
        check(asLocate.session.notice == .held(reason), "\(reason) as locate kind still a scroll notice")
    }

    // Voice: the final must be the same exact scroll, and what was heard must agree.
    let clean = spokenScroll(["아래로", "아래로 조금", "아래로 조금 스크롤"], "아래로 조금 스크롤해 줘")
    check(clean.session.card?.scroll?.direction == .down && clean.session.phase == .confirming, "clean voice scroll card")
    let english = spokenScroll(["scroll", "scroll down"], "scroll down a little")
    check(english.session.card?.scroll?.direction == .down, "English voice scroll card")
    let vetoes: [(String, [String], String, LiveReply, LiveVoiceDoubt)] = [
        ("lost negation", ["아래로 스크롤하지 마"], "아래로 조금 스크롤해 줘", scrollReply(), .lostWords),
        ("lost correction", ["위로 아니 아래로"], "아래로 조금 스크롤해 줘", scrollReply(), .lostWords),
        ("lost stop", ["멈춰 아래로"], "아래로 조금 스크롤해 줘", scrollReply(), .lostWords),
        ("digits heard", ["아래로 3"], "아래로 조금 스크롤해 줘", scrollReply(), .scrollUnclear),
        ("percent heard", ["아래로 50%"], "아래로 조금 스크롤해 줘", scrollReply(), .scrollUnclear),
        ("page heard", ["아래로 한 페이지"], "아래로 조금 스크롤해 줘", scrollReply(), .scrollUnclear),
        ("amount heard", ["아래로 5만 원"], "아래로 조금 스크롤해 줘", scrollReply(), .scrollUnclear),
        ("direction changed", ["위로 조금"], "아래로 조금 스크롤해 줘", scrollReply(), .directionChanged),
        ("English direction changed", ["scroll up"], "scroll down a little", scrollReply(), .directionChanged),
        ("extent to step", ["맨 아래로"], "아래로 조금 스크롤해 줘", scrollReply(), .directionChanged),
        ("step to extent", ["아래로 조금"], "맨 아래로 스크롤해 줘",
         scrollReply(direction: "bottom", from: 420, to: 1000), .directionChanged),
        ("down then top", ["아래로"], "맨 위로 스크롤해 줘", scrollReply(direction: "top", from: 420, to: 0), .directionChanged),
    ]
    for (name, partials, final, card, doubt) in vetoes {
        let v = spokenScroll(partials, final, card: card)
        noCard(v, .voiceDoubt(doubt), "voice veto \(name)")
        check(!v.session.notice.text.isEmpty && v.session.notice.tone == .warning, "\(name) explains")
    }
    noCard(spokenScroll(["아래로 조금"], "아래로 조금 스크롤해 줘", card: scrollReply(direction: "up", from: 420, to: 320)),
           .protocolError, "voice card of another direction")
    noCard(spokenScroll(["3번째 줄 금액"], Harness.spoken, card: scrollReply()), .protocolError, "voice money final, scroll card")
    let moneyVoice = Harness()
    moneyVoice.card()
    check(moneyVoice.session.card?.amount == 15000 && moneyVoice.session.card?.scroll == nil, "money voice card unchanged")
    let moneyVeto = Harness()
    moneyVeto.session.pin(); moneyVeto.session.pressBegan(); moneyVeto.speech.receive?(.listening)
    moneyVeto.speech.receive?(.partial("3번째 줄 금액 바꾸지 마"))
    moneyVeto.speech.receive?(.final(Harness.spoken))
    moneyVeto.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                                  amount: 15000, previous: 12000, row: 3, frames: true, number: 3))
    noCard(moneyVeto, .voiceDoubt(.lostWords), "money veto still applies")

    // A money result never borrows scroll fields.
    let money = Harness()
    money.sent()
    money.channel.reply(scrollVerified(kind: "set_amount", reason: "matched"))
    check(money.session.notice == .unknown, "money readback with scroll fields is unknown")
    let moneyOK = Harness()
    moneyOK.sent()
    moneyOK.channel.reply(reply("verified", reason: "matched", kind: "set_amount"))
    check(moneyOK.session.notice == .verified, "money readback unchanged")

    // Each notice the scroll adds has words.
    for doubt in [LiveVoiceDoubt.directionChanged, .scrollUnclear] {
        check(!LiveNotice.voiceDoubt(doubt).text.isEmpty, "doubt text \(doubt)")
    }
    check(LiveNotice.scrollUnverified.text.contains(LiveNotice.noResend), "unverified says no resend")

    if failures == 0 { print("live-scroll-ui-pass") }
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { scrollRun() })
