// Offscreen visual QA for the real Haejo Live panel (test only).
//
// tests/test_live_panel_render.py builds this in a temporary folder:
//   * the part above "@@ main" is appended to a temporary copy of
//     setup/LiveController.swift, so it can reach the controller's private
//     makePanel()/render() without any production hook;
//   * the part below is main.swift, placed after the stubs and Harness taken
//     from tests/fixtures/live_controller_check.swift (everything before its
//     `@MainActor func run()`).
//
// The panel is built and drawn into a bitmap with cacheDisplay. It is never
// ordered on screen; the app's activation policy is .prohibited and there is
// no run loop, no event monitor, no target lookup, no microphone and no
// screen capture. Every target, transcript and reply is synthetic.
//
// Besides layout, each image is checked for what it tells the person: no
// card action without its card, a card button enabled only once armed, a
// stop control that matches the state, and no success look while working or
// after any stop. Stops are driven through LiveSession, never through events;
// the "ring" is the stub overlay's recorded request, not a drawn highlight.
//
// R3 adds: one coral primary at a time, a cancel beside the card's button,
// a locked look before it arms, the full target only on the card, status
// words that differ for success and refusal, text and edge contrast from the
// panel's own palette, a talk control that never moves between states, a
// narrow-screen width, and idle suggestions that only fill the field (their
// action is called directly; no event is posted).

// MARK: Companion (same file as LiveController)

extension LiveController {
    /// The real panel around an injected session. Never shown.
    func renderPreviewMount(_ session: LiveSession) -> LivePanelWindow {
        self.session = session
        session.onChange = { [weak self] in self?.render() }
        let built = panel ?? makePanel()
        render()
        return built
    }

    /// Lays the panel out at `width` as a narrow screen would, without reading screens.
    func renderUseWidth(_ width: CGFloat) { applyWidth(width) }

    /// The idle suggestion buttons as built.
    var renderSuggestButtons: [NSButton] { suggestButtons }

    /// What one suggestion's action does, called directly (no event): the field's text after it.
    func renderSuggest(_ index: Int) -> String {
        suggestionPressed(suggestButtons[index])
        return field.stringValue
    }

    /// Frames, in `root`, of the card's cancel, its confirm and the talk control.
    func renderFrames(in root: NSView) -> (cancel: NSRect?, confirm: NSRect, hold: NSRect) {
        let cancel = cardCancel.isHiddenOrHasHiddenAncestor ? nil : cardCancel.convert(cardCancel.bounds, to: root)
        return (cancel, confirmControl.convert(confirmControl.bounds, to: root), holdControl.convert(holdControl.bounds, to: root))
    }

    /// The card's lock and countdown line, and the card itself, as laid out.
    var renderLockLine: NSTextField { cardLock }
    var renderCardView: NSView { cardView }
    /// The line under the input row.
    var renderFootnote: NSTextField { keyHint }
    /// The footnote as it reads while the panel is key, set directly: no
    /// window becomes key, nothing activates, no key event is read.
    func renderKeyHint(_ key: Bool) { updateKeyHint(panelKey: key) }
    /// The palette's warning ink (file-private to the controller).
    static var renderWarningInk: NSColor { liveWarning }
}

// Contrast, from the panel's own palette (this part shares its file).

typealias RenderRGB = (r: CGFloat, g: CGFloat, b: CGFloat, a: CGFloat)

@MainActor func renderSRGB(_ color: NSColor, _ appearance: NSAppearance) -> RenderRGB {
    var out: RenderRGB = (0, 0, 0, 0)
    appearance.performAsCurrentDrawingAppearance {
        if let c = color.usingColorSpace(.sRGB) { out = (c.redComponent, c.greenComponent, c.blueComponent, c.alphaComponent) }
    }
    return out
}

func renderOver(_ top: RenderRGB, _ bottom: RenderRGB) -> RenderRGB {
    let a = top.a
    return (top.r * a + bottom.r * (1 - a), top.g * a + bottom.g * (1 - a), top.b * a + bottom.b * (1 - a), 1)
}

func renderContrast(_ x: RenderRGB, _ y: RenderRGB) -> CGFloat {
    func lin(_ c: CGFloat) -> CGFloat { c <= 0.03928 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4) }
    func lum(_ c: RenderRGB) -> CGFloat { 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b) }
    let (a, b) = (lum(x), lum(y))
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)
}

/// The opaque color behind `view`: canvas, then card fill, then chip tint.
@MainActor func renderBackdrop(_ view: NSView, _ appearance: NSAppearance) -> RenderRGB {
    var layers: [NSColor] = []
    var cursor: NSView? = view
    while let current = cursor {
        if let chip = current as? LiveChipView { layers.append(chip.fill) }
        if current is LiveCardView { layers.append(liveCardFill) }
        cursor = current.superview
    }
    var color = renderSRGB(liveCanvas, appearance)
    for layer in layers.reversed() { color = renderOver(renderSRGB(layer, appearance), color) }
    return color
}

/// Text under 4.5:1, or a control edge under 3:1, as drawn in this appearance.
@MainActor func renderContrastAudit(_ root: NSView, appearance: NSAppearance) -> [String] {
    var found: [String] = []
    func walk(_ view: NSView) {
        for sub in view.subviews where !sub.isHidden {
            let back = renderBackdrop(sub, appearance)
            if let field = sub as? NSTextField, !field.isEditable, !field.stringValue.isEmpty {
                var colors: [NSColor] = []
                field.attributedStringValue.enumerateAttribute(.foregroundColor, in: NSRange(location: 0, length: field.attributedStringValue.length)) { value, _, _ in
                    if let color = value as? NSColor { colors.append(color) }
                }
                if colors.isEmpty, let color = field.textColor { colors = [color] }
                for color in colors {
                    let ratio = renderContrast(renderOver(renderSRGB(color, appearance), back), back)
                    if ratio < 4.5 { found.append("low contrast \(String(format: "%.2f", ratio)): '\(field.stringValue.prefix(20))'") }
                }
            }
            if let control = sub as? LivePointerControl {
                var palette: (fill: NSColor, edge: NSColor?, text: NSColor) = (.clear, nil, .clear)
                appearance.performAsCurrentDrawingAppearance { palette = control.palette }
                let fill = renderOver(renderSRGB(palette.fill, appearance), back)
                let text = renderContrast(renderOver(renderSRGB(palette.text, appearance), fill), fill)
                if text < 4.5 { found.append("low contrast \(String(format: "%.2f", text)): button '\(control.title)'") }
                if let edge = palette.edge {
                    let ratio = renderContrast(renderOver(renderSRGB(edge, appearance), back), back)
                    if ratio < 3 { found.append("weak edge \(String(format: "%.2f", ratio)): button '\(control.title)'") }
                }
            }
            if !(sub is NSControl) { walk(sub) }
        }
    }
    walk(root)
    return found
}

// @@ main

// MARK: Scenes

@MainActor func renderTarget() -> LiveTarget {
    // A pid no process can have, so no real app's icon or state is read.
    LiveTarget(bundle: "com.apple.Safari", pid: pid_t(Int32.max), windowID: 77,
               frame: CGRect(x: 0, y: 0, width: 1200, height: 800), name: "Safari")
}

let renderSpoken = "두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마"

/// Speech press, final, then the runtime offers a card. The session's voice
/// check may still veto it; scenes say whether a card must be on screen.
@MainActor func renderCard(_ h: Harness, text: String = renderSpoken, partial: String? = nil, kind: String = "set_amount",
                           reason: String = "awaiting_confirmation", label: String = "식비 금액",
                           amount: Int = 50_000, previous: Int? = 18_000, row: Int = 2, armed: Bool = true) {
    h.session.pin()
    h.session.pressBegan()
    h.speech.receive?(.listening)
    h.speech.receive?(.partial(partial ?? text))
    h.session.pressEnded()
    h.speech.receive?(.final(text))
    h.channel.reply(reply("confirm", reason: reason, kind: kind, token: token, label: label, amount: amount,
                          previous: previous, row: row, frames: true, number: row))
    if armed { h.advance(LiveSession.cardArmDelay + 0.1) }
}

/// "아래로 조금 스크롤해 줘" spoken; the runtime offers the scroll card 42% → 52%.
let renderScrollWords = "아래로 조금 스크롤해 줘"
@MainActor func renderScrollReply(_ state: String, reason: String, token: String? = nil, frames: Bool = false,
                                  direction: String? = "down", from: Int? = 425, to: Int? = 525) -> LiveReply {
    var made = reply(state, reason: reason, kind: "scroll", token: token, frames: frames)
    made.direction = direction; made.scrollFrom = from; made.scrollTo = to
    return made
}

@MainActor func renderScroll(_ h: Harness, armed: Bool = true) {
    h.session.pin()
    h.session.pressBegan()
    h.speech.receive?(.listening)
    h.speech.receive?(.partial("아래로 조금"))
    h.session.pressEnded()
    h.speech.receive?(.final(renderScrollWords))
    h.channel.reply(renderScrollReply("confirm", reason: "awaiting_scroll_confirmation", token: token, frames: true))
    renderExpect(h.session.card?.scroll?.direction == .down && h.session.card?.amount == nil, "scroll card \(h.session.notice)")
    renderRing(h, number: nil)
    if armed { h.advance(LiveSession.cardArmDelay + 0.1) }
}

/// The scroll card pressed once by pointer, in flight.
@MainActor func renderScrolled(_ h: Harness) {
    renderScroll(h)
    h.session.confirm(byPointer: true)
    renderExpect(h.channel.log.filter { $0 == "confirm \(token)" }.count == 1, "scroll confirm sent once")
}

/// Which numbers the stub overlay "draws" for a marks request; the real one decides by occlusion.
@MainActor enum RenderMarks {
    static var draw: ([[Int]]) -> [Int] = { rows in rows.map { $0[0] } }
}

extension LiveOverlay {
    /// The stub's witness of LiveOverlayDriving.showMarks; records nothing on screen.
    @discardableResult
    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int] {
        RenderMarks.draw(marks)
    }
}

let renderSurveyCounts: [String: Int] = ["button": 5, "link": 2, "search": 1, "text": 3, "checkbox": 0, "radio": 0,
                                         "popup": 1]

@MainActor func renderSurveyReply(_ reason: String, counts: [String: Int]? = renderSurveyCounts,
                                  ordered: [String]? = ["button", "search", "text", "popup"], markKind: String? = nil,
                                  marks: [[Int]]? = nil, state: String = "surveyed") -> LiveReply {
    var made = LiveReply(state: state, reason: reason, kind: "survey", token: nil, label: nil, amount: nil, previous: nil,
                         row: nil, windowFrame: state == "surveyed" ? CGRect(x: 0, y: 0, width: 1200, height: 800) : nil,
                         targetFrame: nil, number: nil)
    made.surveyCounts = counts; made.surveyOrdered = ordered; made.markKind = markKind; made.marks = marks
    return made
}

/// Typed survey question, then the runtime's answer; `draw` says which numbers the overlay drew.
@MainActor func renderSurvey(_ h: Harness, _ text: String, _ answer: LiveReply,
                             draw: @escaping ([[Int]]) -> [Int] = { rows in rows.map { $0[0] } }) {
    RenderMarks.draw = draw
    h.session.pin()
    h.session.submit(text)
    renderExpect(h.channel.log.last == "final \(text)", "survey final not handed over")
    h.channel.reply(answer)
    renderExpect(!h.channel.log.contains { $0.hasPrefix("confirm") } && h.session.card == nil, "survey sent or offered something")
}

let renderMarkRows = [[1, 40, 120, 80, 24], [2, 130, 120, 80, 24], [3, 220, 120, 80, 24], [5, 40, 300, 96, 24]]

struct RenderScene {
    let name: String
    let expect: [String]          // text that must be visible somewhere
    let card: Bool                // a confirmation card (and its button) must, or must not, be visible
    var forbid: [String] = []     // text that must not be visible anywhere
    var busy: Bool? = nil         // a directive must, or must not, still be in flight
    let build: @MainActor (Harness) -> Void
}

/// Session and stub facts a scene's build found wrong; reset per image.
var renderSceneFindings: [String] = []
@MainActor func renderExpect(_ condition: Bool, _ what: String) {
    if !condition { renderSceneFindings.append(what) }
}

/// Speech press whose final the runtime holds with `reason`.
@MainActor func renderHeld(_ h: Harness, text: String, reason: String) {
    h.session.pin(); h.session.pressBegan()
    h.speech.receive?(.listening); h.speech.receive?(.partial(text))
    h.session.pressEnded(); h.speech.receive?(.final(text))
    h.channel.reply(reply("held", reason: reason))
}

// In-flight stages. Every reply below is synthetic; the ring is the stub's.

/// Pinned, pressed and listening with `partial` as the caption.
@MainActor func renderListen(_ h: Harness, partial: String = renderSpoken) {
    h.session.pin(); h.session.pressBegan()
    h.speech.receive?(.listening); h.speech.receive?(.partial(partial))
}

/// Released; the final is with the runtime and no reply has come yet.
@MainActor func renderFinal(_ h: Harness, _ text: String = renderSpoken) {
    h.session.pressEnded(); h.speech.receive?(.final(text))
}

/// The runtime's display-only preview of the place it would change.
@MainActor func renderPreview(_ h: Harness) {
    h.channel.reply(reply("preview", label: "식비 금액", amount: 50_000, previous: 18_000, row: 2, frames: true, number: 2))
}

/// "식비 금액 어디야?" spoken, and the runtime locates row 2 with a reference.
@MainActor func renderLocate(_ h: Harness) {
    renderListen(h, partial: "식비 금액 어디야"); renderFinal(h, "식비 금액 어디야?")
    h.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비 금액", row: 2,
                          frames: true, number: 2, reference: digest))
}

/// The stub ring was last asked for the pinned window with badge `number`.
@MainActor func renderRing(_ h: Harness, number: Int?) {
    let last = h.overlay.shown.last
    renderExpect(last?.0 == renderTarget().windowID && last?.1 == renderTarget().pid && last?.2 == number,
                 "ring request \(String(describing: last))")
}

/// Card shown and armed, then one synthetic pointer approval. Sent exactly once.
@MainActor func renderApproved(_ h: Harness) {
    renderCard(h)
    h.session.confirm(byPointer: true)
    renderExpect(h.channel.log.filter { $0 == "confirm \(token)" }.count == 1, "confirm sent once")
}

/// Stop, then a late success reply that must not count.
@MainActor func renderStopThenLateSuccess(_ h: Harness, runtime: Bool = false) {
    let clears = h.overlay.clears
    if runtime { h.session.runtimeStopAll() } else { h.session.stop() }
    renderExpect(h.overlay.clears > clears && !h.overlay.isShowing, "ring not cleared at once")
    renderExpect(h.channel.log.last == "cancel", "directive not cancelled at once")
    renderExpect(h.speech.log.last == "cancel", "speech not cancelled at once")
    h.channel.reply(reply("verified"))
    h.session.confirm(byPointer: true)
    renderExpect(h.channel.log.filter { $0.hasPrefix("confirm") }.count <= 1, "confirm sent after stop")
}

@MainActor func renderScenes() -> [RenderScene] {
    let longLabel = "출장 식비 · 고객사 미팅 후 저녁 식사 및 회의실 다과 비용 (영수증 3장 합산, 부가세 포함, 법인카드 사용분 제외)"
    // Long synthetic boundary text, used only for the typed layout scene below.
    let longText = String(repeating: "출장 식비 영수증 합산 금액을 다시 확인하고 ", count: 4)
        + "10000번째 줄 금액을 999,999,999,999원으로 바꿔 줘"
    let unclear = "두 번째 줄 천원을 입력해 주세요. 아니, 천원을 입력해 주세요."
    return [
        RenderScene(name: "idle", expect: ["Safari", LiveNotice.ready.text], card: false) { $0.session.pin() },
        RenderScene(name: "no-target", expect: [LiveNotice.targetText(.covered), "대상 지정", "마이크 꺼짐"],
                    card: false, forbid: ["스페이스", "누르고 말하기", "Return"]) { h in
            h.target = .failure(.covered); h.session.pin()
        },
        RenderScene(name: "target-expired", expect: [LiveNotice.targetText(.expired), "대상 지정", "마이크 꺼짐"],
                    card: false, forbid: ["스페이스", "누르고 말하기", "Return"]) { h in
            h.session.pin()
            h.advance(LiveSession.targetIdleLimit + 1)
            renderExpect(h.session.target == nil, "expired target still available")
        },
        RenderScene(name: "listening", expect: ["5만 원", LiveNotice.listening.text], card: false) { h in
            h.session.pin(); h.session.pressBegan()
            h.speech.receive?(.listening); h.speech.receive?(.partial(renderSpoken))
        },
        // Successful spoken correction: 3만 원 → 아니 5만 원, card for 50,000원.
        RenderScene(name: "confirm-arming", expect: ["18,000원", "50,000원", "식비 금액"], card: true) { renderCard($0, armed: false) },
        // The card is the whole instruction: no line under it says "check the card".
        RenderScene(name: "confirm", expect: ["18,000원", "50,000원", "식비 금액", "승인 대기"], card: true,
                    forbid: [LiveNotice.confirm("set_amount").text, "확인 필요"]) { renderCard($0) },
        // The card's last seconds on the synthetic clock: the same card, its
        // countdown in warning ink, nothing else changed or added.
        RenderScene(name: "confirm-soon", expect: ["50,000원", "9초 남음", "승인 시간은 30초예요"], card: true,
                    forbid: ["뒤 만료", "30초 남음"], busy: true) { h in
            renderCard(h)
            h.advance(LiveSession.cardLifetime - LiveSession.cardArmDelay - 0.1 - 8.5)
            renderExpect(h.session.cardRemainingSeconds == 9 && h.session.cardArmed, "remaining \(String(describing: h.session.cardRemainingSeconds))")
            renderExpect(h.channel.log.allSatisfy { !$0.hasPrefix("confirm") }, "confirm sent by time")
        },
        // The amount comes from the paired field, not from speech.
        RenderScene(name: "submit", expect: ["50,000원", "식비 금액", "로컬 테스트 페이지 전용"], card: true,
                    forbid: [LiveNotice.confirm("submit").text]) {
            renderCard($0, text: "두 번째 줄 제출해 줘", kind: "submit", reason: "awaiting_demo_submit", previous: nil)
        },
        RenderScene(name: "held", expect: [LiveNotice.held("rows_ambiguous").text], card: false) {
            renderHeld($0, text: renderSpoken, reason: "rows_ambiguous")
        },
        RenderScene(name: "verified", expect: [LiveNotice.verified.text], card: false) { h in
            renderCard(h)
            h.session.confirm(byPointer: true)
            h.channel.reply(reply("verified"))
        },
        // Boundary layout only: card protocol/UI capacity (long label, row 10000,
        // maximum planned amount and a large previous value) via a synthetic reply on the TYPED path.
        // "10000번째 줄" is not a supported ordinal in the voice or Python grammar,
        // and the voice guard rightly refuses it on every speech press.
        RenderScene(name: "long", expect: ["999,999,999,999원", "123,456,789,012원"], card: true) { h in
            h.session.pin()
            h.session.submit(longText)
            h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token,
                                  label: longLabel, amount: 999_999_999_999, previous: 123_456_789_012,
                                  row: 10_000, frames: true, number: 10_000))
            h.advance(LiveSession.cardArmDelay + 0.1)
        },
        // Spoken correction without two digit amounts: the offered 1,000원 card is vetoed.
        RenderScene(name: "voice-correction-unclear", expect: [LiveNotice.voiceDoubt(.correctionUnclear).text], card: false) {
            renderCard($0, text: unclear, amount: 1_000, previous: nil, armed: false)
        },
        // "하지 마" heard while speaking but gone from the final: vetoed.
        RenderScene(name: "voice-lost-words", expect: [LiveNotice.voiceDoubt(.lostWords).text], card: false) {
            renderCard($0, text: "두 번째 줄 금액을 5만 원으로 바꿔 줘", partial: "두 번째 줄 금액을 5만 원으로 바꾸지 마",
                       armed: false)
        },
        RenderScene(name: "held-malformed-amount", expect: [LiveNotice.held("malformed_amount").text], card: false) {
            renderHeld($0, text: "두 번째 줄 금액을 오만 원으로 바꿔 줘", reason: "malformed_amount")
        },
        RenderScene(name: "held-incomplete-correction", expect: [LiveNotice.held("incomplete_correction").text], card: false) {
            renderHeld($0, text: "두 번째 줄 금액을 3만 원 아니 바꿔 줘", reason: "incomplete_correction")
        },
        // While still talking the runtime previews field, row and planned
        // amount. Nothing is offered yet: no card, no confirm or submit.
        RenderScene(name: "partial-preview", expect: ["듣는 중", "5만 원", LiveNotice.listening.text,
                                                      "찾은 항목 · 식비 금액 · 2번째 줄", "18,000원 → 50,000원"],
                    card: false, busy: true) { h in
            renderListen(h); renderPreview(h)
            renderRing(h, number: 2)
            renderExpect(h.overlay.isShowing, "stub ring not up")
        },
        // Released: the final is with the runtime, the preview stays and stop stays live.
        // Fast path: no elapsed text before the first mark.
        RenderScene(name: "thinking", expect: ["확인 중", LiveNotice.thinking.text, "찾은 항목 · 식비 금액 · 2번째 줄"],
                    card: false, forbid: ["경과"], busy: true) { h in
            renderListen(h); renderPreview(h); renderFinal(h)
            renderExpect(h.channel.log.last == "final \(renderSpoken)", "final not handed over")
        },
        // A located place the stub overlay shows, with a one-use reference for "오른쪽 거".
        RenderScene(name: "located", expect: ["찾음", LiveNotice.located(followUp: true).text,
                                              "찾은 항목 · 식비 금액 · 2번째 줄"],
                    card: false, busy: false) { h in
            renderLocate(h)
            renderRing(h, number: 2)
            renderExpect(h.overlay.isShowing, "stub ring not up")
            renderExpect(h.session.holdsLocateReference, "reference not held")
            renderExpect(h.session.notice == .located(followUp: true), "notice \(h.session.notice)")
        },
        // The overlay refuses the ring (covered, moved, off screen): nothing claims a place.
        RenderScene(name: "locate-refused", expect: ["멈춤", LiveNotice.locateHidden.text], card: false,
                    forbid: ["찾은 항목", LiveNotice.located(followUp: false).text], busy: false) { h in
            h.overlay.refuses = true
            renderLocate(h)
            renderRing(h, number: 2)
            renderExpect(!h.overlay.isShowing, "stub ring up although refused")
            renderExpect(!h.session.holdsLocateReference && h.session.focus == nil, "reference or focus kept")
            renderExpect(h.session.notice == .locateHidden, "notice \(h.session.notice)")
        },
        // After the one pointer approval: in flight, never success yet.
        RenderScene(name: "working", expect: ["결과 확인 중", "확인 중단", "되돌릴 수 없어요", LiveNotice.working.text], card: false,
                    forbid: [LiveNotice.verified.text, "경과", "실행 중", "취소", "누르고 말하기"], busy: true) { h in
            renderApproved(h)
            renderExpect(h.session.phase == .working, "phase \(h.session.phase)")
        },
        // Slow waits: only the elapsed mark really passed, no estimate, percent or stage.
        RenderScene(name: "thinking-slow", expect: ["확인 중 · 5초 경과", LiveNotice.thinking.text], card: false,
                    forbid: ["%", "남음", "10초 경과"], busy: true) { h in
            renderListen(h); renderFinal(h)
            h.advance(5)
            renderExpect(h.session.phase == .thinking && h.session.waited == 5, "phase \(h.session.phase) waited \(String(describing: h.session.waited))")
        },
        RenderScene(name: "working-slow", expect: ["결과 대기 · 10초 경과", "확인 중단", LiveNotice.working.text], card: false,
                    forbid: [LiveNotice.verified.text, "%", "남음", "20초 경과", "실행 중", "취소", "누르고 말하기"], busy: true) { h in
            renderApproved(h)
            h.advance(10)
            renderExpect(h.session.phase == .working && h.session.waited == 10, "phase \(h.session.phase) waited \(String(describing: h.session.waited))")
            renderExpect(h.channel.log.filter { $0.hasPrefix("confirm") }.count == 1, "confirm sent once")
        },
        // Closed while working, then pinned again: the possibly applied input stays uncertain.
        RenderScene(name: "reopen-uncertain", expect: [LiveNotice.uncertain.text, renderResultChip, renderResultCaption, "Safari"],
                    card: false, forbid: [LiveNotice.verified.text, LiveNotice.ready.text, "실행 중", "결과 확인 중", "경과"], busy: false) { h in
            renderApproved(h)
            h.advance(2)
            renderExpect(h.session.waited == 2, "no mark before close")
            h.session.close(); h.session.pin()
            renderExpect(h.session.notice == .uncertain && h.session.waited == nil, "notice \(h.session.notice)")
            h.advance(30)
            renderExpect(h.channel.log.filter { $0.hasPrefix("confirm") }.count == 1 && h.session.waited == nil,
                         "resent or marked after reopen")
        },
        // The runtime could not tell whether it ran; closed and pinned again, it still asks for a check.
        RenderScene(name: "reopen-unknown", expect: [LiveNotice.unknown.text, renderResultChip, renderResultCaption],
                    card: false, forbid: [LiveNotice.verified.text, LiveNotice.ready.text], busy: false) { h in
            renderApproved(h)
            h.channel.reply(reply("unknown"))
            h.session.close(); h.session.pin()
            renderExpect(h.session.notice == .unknown && h.session.caption.isEmpty, "notice \(h.session.notice)")
            renderExpect(h.channel.log.filter { $0.hasPrefix("confirm") }.count == 1, "confirm resent")
        },
        // A failed repin can't replace the result alert. Input stays off.
        RenderScene(name: "repin-failed", expect: [LiveNotice.unknown.text, renderResultChip, renderResultCaption, "대상 지정"],
                    card: false, forbid: [LiveNotice.verified.text, LiveNotice.ready.text, "누르고 말하기"], busy: false) { h in
            renderApproved(h)
            h.channel.reply(reply("unknown"))
            h.session.close()
            h.target = .failure(.covered)
            h.session.pin()
            renderExpect(h.session.notice == .unknown && h.session.target == nil, "failed repin lost warning")
            renderExpect(h.channel.log.filter { $0.hasPrefix("confirm") }.count == 1, "confirm resent on failed repin")
        },
        // An incomplete new request must never replace the earlier result alert.
        RenderScene(name: "unknown-early-release", expect: [LiveNotice.unknown.text, renderResultChip, renderResultCaption,
                                                             "버튼을 일찍 놓아 새 요청은 보내지 않았어요."],
                    card: false, forbid: ["다시 눌러", "누르고 말하기", "취소했어요"], busy: false) { h in
            renderApproved(h)
            h.channel.reply(reply("unknown"))
            h.session.pressBegan()
            h.speech.eventsInFinish = [.unavailable("released_early")]
            h.session.pressEnded()
            renderExpect(h.session.notice == .speech("released_early") && h.session.unresolvedNotice == .unknown,
                         "early release replaces alert")
        },
        RenderScene(name: "unknown-editing", expect: [LiveNotice.unknown.text, renderResultChip, renderResultCaption,
                                                       "듣고 있던 말은 보내지 않았어요."],
                    card: false, forbid: ["이전 요청을 취소", "누르고 말하기"], busy: false) { h in
            renderApproved(h)
            h.channel.reply(reply("unknown"))
            h.session.pressBegan()
            h.speech.receive?(.listening)
            h.session.textEdited()
            renderExpect(h.session.notice == .editing && h.session.unresolvedNotice == .unknown, "editing replaces alert")
        },
        RenderScene(name: "unknown-invalid", expect: [LiveNotice.unknown.text, renderResultChip, renderResultCaption,
                                                       "새 입력이 200자를 넘었어요."],
                    card: false, forbid: ["다시 눌러", "누르고 말하기"], busy: false) { h in
            renderApproved(h)
            h.channel.reply(reply("unknown"))
            h.session.submit(String(repeating: "한", count: 201))
            renderExpect(h.session.notice == .tooLong && h.session.unresolvedNotice == .unknown, "invalid input replaces alert")
        },
        // Run once without a readback: the request stays visible below the instruction to check first.
        RenderScene(name: "dispatched", expect: [LiveNotice.dispatched.text, renderResultChip, renderResultCaption, "5만 원"], card: false,
                    forbid: [LiveNotice.verified.text, "누르고 말하기"], busy: false) { h in
            renderApproved(h)
            h.channel.reply(reply("dispatched"))
            renderExpect(h.session.notice == .dispatched && h.session.phase == .finished, "notice \(h.session.notice)")
        },
        // Stop while talking: microphone, directive and ring end in the same turn.
        RenderScene(name: "stop-listening", expect: [LiveNotice.stopped.text, "대기"], card: false,
                    forbid: ["찾은 항목"], busy: false) { h in
            renderListen(h); renderPreview(h)
            renderStopThenLateSuccess(h)
            renderExpect(h.session.preview == nil && h.session.caption.isEmpty, "preview or caption left")
        },
        // Stop on an armed card before its button: nothing was sent, plain stop.
        RenderScene(name: "stop-before-confirm", expect: [LiveNotice.stopped.text, "대기"], card: false,
                    forbid: [LiveNotice.uncertain.text, "50,000원"], busy: false) { h in
            renderCard(h)
            renderStopThenLateSuccess(h)
            renderExpect(!h.channel.log.contains { $0.hasPrefix("confirm") }, "confirm sent")
            renderExpect(h.session.notice == .stopped, "notice \(h.session.notice)")
        },
        // Stop after the button: the input may have happened; uncertain, never success.
        RenderScene(name: "stop-after-press", expect: [LiveNotice.uncertain.text], card: false,
                    forbid: [LiveNotice.verified.text, LiveNotice.stopped.text], busy: false) { h in
            renderApproved(h)
            renderStopThenLateSuccess(h)
            renderExpect(h.session.notice == .uncertain, "notice \(h.session.notice)")
        },
        // Haejo's global stop (helper Esc, menu stop-all) after the button: same uncertainty.
        RenderScene(name: "runtime-stop-after-press", expect: [LiveNotice.uncertain.text], card: false,
                    forbid: [LiveNotice.verified.text, LiveNotice.stoppedByRuntime.text], busy: false) { h in
            renderApproved(h)
            renderStopThenLateSuccess(h, runtime: true)
            renderExpect(h.session.notice == .uncertain, "notice \(h.session.notice)")
        },
        // Scroll: direction and real positions (one decimal), never a page or an amount.
        RenderScene(name: "scroll-confirm", expect: ["스크롤 확인", "42.5%", "52.5%", "아래로 조금 · 이 창의 세로 스크롤 영역",
                                                    "승인 대기"],
                    card: true, forbid: ["페이지", "이 금액 입력", "식비 금액", "번째 줄", LiveNotice.confirm("scroll").text], busy: true) { renderScroll($0) },
        // Only the pressed scroll's own readback reads as done.
        RenderScene(name: "scroll-verified", expect: ["완료", LiveNotice.scrollVerified(LiveScrollPlan(direction: "down", from: 425, to: 525)!).text],
                    card: false, forbid: [LiveNotice.verified.text, renderResultChip], busy: false) { h in
            renderScrolled(h)
            h.channel.reply(renderScrollReply("verified", reason: "scroll_matched"))
            renderExpect(h.session.notice.tone == .success, "notice \(h.session.notice)")
        },
        // No readback: it may have moved; the person checks, nothing repeats.
        RenderScene(name: "scroll-unknown", expect: [LiveNotice.scrollUnverified.text, renderResultChip, renderResultCaption, renderScrollWords],
                    card: false, forbid: ["완료", "스크롤했어요", "누르고 말하기"], busy: false) { h in
            renderScrolled(h)
            h.channel.reply(renderScrollReply("unknown", reason: "dispatch_unknown", direction: nil, from: nil, to: nil))
            renderExpect(h.session.notice == .scrollUnverified, "notice \(h.session.notice)")
            renderExpect(h.channel.log.filter { $0.hasPrefix("confirm") }.count == 1, "scroll confirm resent")
        },
        // Refused before any card: says why and what to do; nothing sent.
        RenderScene(name: "scroll-refused", expect: ["멈춤", LiveNotice.held("scroll_area_covered").text], card: false,
                    forbid: ["스크롤하기"], busy: false) { h in
            renderListen(h, partial: "맨 위로")
            renderFinal(h, "맨 위로 스크롤해 줘")
            h.channel.reply(renderScrollReply("held", reason: "scroll_area_covered", direction: nil, from: nil, to: nil))
            renderExpect(!h.channel.log.contains { $0.hasPrefix("confirm") }, "confirm sent")
        },
        // Survey: counts per role first, how to go on, never a sum.
        RenderScene(name: "survey-counted", expect: ["버튼 5개 · 링크 2개 · 검색창 1개 · 입력칸 3개 · 팝업 버튼 1개", "완료",
                                                    "첫 번째 버튼 찾아줘", "버튼에 번호 붙여줘"],
                    card: false, forbid: ["12개", "총"], busy: false) {
            renderSurvey($0, "이 화면에 뭐가 있어?", renderSurveyReply("survey_counted"))
        },
        // Marks: only numbers really drawn; left-out and untargetable numbers said apart.
        RenderScene(name: "survey-marked", expect: ["번호를 붙인 버튼 1번, 5번", "번호 표시 중 · 5초", "2번, 3번은 가려지거나 겹쳐서", "4번은 꺼져 있거나",
                                                   "첫 번째 버튼 찾아줘", "다섯 번째 버튼 찾아줘"],
                    card: false, forbid: ["1번, 2번", "1 · 5", "빠진"], busy: false) {
            renderSurvey($0, "버튼에 번호 붙여줘", renderSurveyReply("survey_marked", markKind: "button", marks: renderMarkRows),
                         draw: { _ in [1, 5] })
        },
        // Five seconds later: no claim the numbers are still up.
        RenderScene(name: "survey-marks-ended", expect: ["번호 표시가 끝났어요", "끝남", "첫 번째 버튼 찾아줘"], card: false,
                    forbid: ["5초 동안", "번호 표시 중", "번호를 붙인 버튼"], busy: false) { h in
            renderSurvey(h, "버튼에 번호 붙여줘", renderSurveyReply("survey_marked", markKind: "button", marks: renderMarkRows))
            h.advance(LiveSession.marksLifetime + 0.1)
            renderExpect(!h.session.showsMarks, "marks still claimed")
        },
        // The overlay drew none: a warning, no suggestion, nothing claimed.
        RenderScene(name: "survey-marks-none", expect: ["번호를 하나도 표시하지 못했어요", "멈춤"], card: false,
                    forbid: ["번호를 붙인", "번째 버튼 찾아줘"], busy: false) {
            renderSurvey($0, "버튼에 번호 붙여줘", renderSurveyReply("survey_marked", markKind: "button", marks: renderMarkRows),
                         draw: { _ in [] })
        },
        RenderScene(name: "survey-empty", expect: ["찾을 수 있는 컨트롤이 없어요", "끝남"], card: false,
                    forbid: ["번째", "0개"], busy: false) {
            renderSurvey($0, "이 화면에 뭐가 있어?", renderSurveyReply("survey_counted",
                                                                 counts: renderSurveyCounts.mapValues { _ in 0 }, ordered: []))
        },
        // Every role, large counts and several that cannot be named by ordinal: long Korean wraps whole.
        RenderScene(name: "survey-long", expect: ["버튼 200개 이상", "링크 187개 ·", "팝업 버튼 200개 이상", "링크, 체크박스, 라디오 버튼은", "첫 번째 버튼 찾아줘"],
                    card: false, busy: false) {
            renderSurvey($0, "이 화면에 뭐가 있어?",
                         renderSurveyReply("survey_counted", counts: ["button": 200, "link": 187, "search": 3, "text": 64,
                                                                     "checkbox": 12, "radio": 9, "popup": 200],
                                           ordered: ["button", "search", "text", "popup"]))
        },
        RenderScene(name: "survey-refused", expect: [LiveNotice.surveyHeld("snapshot_incomplete").text, "멈춤"], card: false,
                    forbid: ["바꾸지 않았어요", "번째 버튼 찾아줘"], busy: false) {
            renderSurvey($0, "이 화면에 뭐가 있어?",
                         renderSurveyReply("snapshot_incomplete", counts: nil, ordered: nil, state: "held"))
        },
        // Numbers were shown and have ended; the window changed since. "2번 버튼 어디야?"
        // goes out as its own words only, the runtime reads the window afresh and
        // finds today's second button ('취소'). Nothing of the old marks is reused,
        // renumbered or sent; the answer is a ring and a name, never an action.
        RenderScene(name: "survey-rank-located", expect: ["“2번 버튼 어디야?”", "찾음", "찾은 항목 · 취소",
                                                         LiveNotice.located(followUp: true).text],
                    card: false, forbid: ["번호를 붙인", "번호 표시", "1번, 5번", "다섯 번째", "저장"], busy: false) { h in
            renderSurvey(h, "버튼에 번호 붙여줘", renderSurveyReply("survey_marked", markKind: "button", marks: renderMarkRows),
                         draw: { _ in [1, 5] })
            h.advance(LiveSession.marksLifetime + 0.1)
            renderExpect(!h.session.showsMarks, "old marks still claimed")
            let sent = h.channel.log.count
            let marksDrawn = h.overlay.shown.count
            h.session.pressBegan(); h.speech.receive?(.listening); h.speech.receive?(.partial("2번 버튼 어디야"))
            h.session.pressEnded(); h.speech.receive?(.final("2번 버튼 어디야?"))
            let out = Array(h.channel.log.dropFirst(sent))
            renderExpect(out.contains("final 2번 버튼 어디야?"), "final not handed over: \(out)")
            renderExpect(!out.contains { $0.hasPrefix("reference") || $0.hasPrefix("confirm") || $0.contains("취소") },
                         "the old survey travelled with the question: \(out)")
            // The fresh read's answer: a different window, its second button now '취소'.
            h.channel.reply(LiveReply(state: "located", reason: "target_located", kind: "locate", token: nil, label: "취소",
                                      amount: nil, previous: nil, row: nil, windowFrame: CGRect(x: 0, y: 0, width: 1200, height: 800),
                                      targetFrame: CGRect(x: 640, y: 520, width: 96, height: 28), number: nil, reference: digest))
            renderExpect(h.session.notice == .located(followUp: true), "notice \(h.session.notice)")
            renderExpect(h.overlay.shown.count == marksDrawn + 1 && h.overlay.shown.last?.2 == nil,
                         "one plain ring, no badge: \(String(describing: h.overlay.shown.last))")
            renderExpect(!h.session.showsMarks && h.session.card == nil
                         && !h.channel.log.contains { $0.hasPrefix("confirm") }, "an answer, no action")
        },
    ]
}

/// Scenes drawn again at a narrow width, as a small or zoomed screen gets them:
/// 400 by default, or `--compact-width` (360 is LiveController.compactWidth,
/// the narrowest panel) for a separate stress output with the same file names.
@MainActor enum RenderWidth { static var compact: CGFloat = 400 }
let renderCompactScenes = ["idle", "no-target", "target-expired", "partial-preview", "confirm-arming", "confirm", "confirm-soon", "submit",
                           "held", "long", "located", "working", "working-slow", "reopen-uncertain", "reopen-unknown", "repin-failed",
                           "unknown-early-release", "unknown-editing", "unknown-invalid", "dispatched", "stop-listening",
                           "stop-before-confirm", "stop-after-press", "scroll-confirm", "scroll-verified",
                           "scroll-unknown", "scroll-refused", "survey-counted", "survey-marked", "survey-marks-ended",
                           "survey-marks-none", "survey-empty", "survey-long", "survey-refused", "survey-rank-located"]

/// A confirm control with no hidden ancestor up to `root`.
@MainActor func renderCardShown(_ root: NSView) -> Bool {
    func shown(_ view: NSView) -> Bool {
        var cursor: NSView? = view
        while let current = cursor, current !== root {
            if current.isHidden || current.alphaValue == 0 { return false }
            cursor = current.superview
        }
        return view.frame.width > 0 && view.frame.height > 0
    }
    func find(_ view: NSView) -> Bool {
        view.subviews.contains { ($0 is LiveConfirmControl && shown($0)) || find($0) }
    }
    return find(root)
}

/// Views of type `T` with no hidden or transparent ancestor up to `root`.
@MainActor func renderVisible<T: NSView>(_ root: NSView, _ type: T.Type) -> [T] {
    var out: [T] = []
    for sub in root.subviews where !sub.isHidden && sub.alphaValue > 0 {
        if let match = sub as? T, sub.frame.width > 0, sub.frame.height > 0 { out.append(match) }
        out += renderVisible(sub, type)
    }
    return out
}

/// The chip and headline of every unverified result, with and without a transcript.
let renderResultChip = "결과 미확인"
let renderResultCaption = "이전 요청을 보낸 창을 먼저 확인해 주세요."

/// Spare width a single-line field keeps beyond its text, in points.
let renderFieldSlack: CGFloat = 6

/// Every card's action title; none may be on screen without its card.
let renderActionTitles = ["이 금액 입력", "제출하기", "Flow 실행", "스크롤하기"]

/// Controls that would mislead: an action without a card, a card button
/// clickable before it arms, or a stop control that does not match the state.
@MainActor func renderControlAudit(_ root: NSView, session: LiveSession) -> [String] {
    var found: [String] = []
    let pointer = renderVisible(root, LivePointerControl.self)
    let buttons = renderVisible(root, NSButton.self)
    let titles = pointer.map(\.title) + buttons.map(\.title)
    if session.card == nil {
        for title in renderActionTitles where titles.contains(title) { found.append("action without card: \(title)") }
    }
    let confirms = pointer.compactMap { $0 as? LiveConfirmControl }
    if confirms.count > 1 { found.append("\(confirms.count) confirm controls") }
    if let control = confirms.first {
        if control.isEnabled != session.cardArmed { found.append("confirm enabled \(control.isEnabled), armed \(session.cardArmed)") }
        if control.title != session.card?.buttonTitle { found.append("confirm title \(control.title)") }
    }
    // Exactly one way to stop or clear. A pending card owns its single cancel.
    let stop = session.card != nil ? "취소" : session.phase == .working ? "확인 중단" : session.isBusy ? "중단" : "지우기"
    let stops = buttons.filter { ["취소", "중단", "확인 중단", "지우기"].contains($0.title) }
    if stops.count != 1 || stops.first?.title != stop || stops.first?.isEnabled != true {
        found.append("stop control \(stops.map { "\($0.title) \($0.isEnabled)" }), want \(stop)")
    }
    // Copy that matches the state: the hint names the button as it reads, an
    // unverified result is the headline with nothing inviting a repeat, and
    // a plain idle panel still says 대기.
    let texts = renderTexts(root)
    let all = texts.joined(separator: "\n")
    let unverified = !session.isBusy
        && (session.unresolvedNotice != nil || [LiveNotice.uncertain, .unknown, .dispatched, .scrollUnverified].contains(session.notice))
    if !session.isBusy {
        for wrong in ["중단 버튼", "Esc로 중단", "멈추려면 중단"] where all.contains(wrong) { found.append("idle copy names 중단: \(wrong)") }
        let next = unverified ? "지우기로 안내와 입력만 지워요"
            : session.target == nil ? "‘대상 지정’을 누르면 입력과 마이크를 쓸 수 있어요" : "지우기로 패널을 비워요"
        if !all.contains(next) || all.contains("지우기로 화면") { found.append("idle hint should explain \(next)") }
        if session.target == nil {
            let pin = buttons.first { $0.title == "대상 지정" }
            if pin?.isEnabled != true || (pin?.image != nil) == unverified {
                found.append("repin emphasis should yield to any result alert")
            }
        }
    } else if all.contains("지우기로") {
        found.append("busy copy names 지우기")
    }
    if all.contains("Esc") { found.append("Esc named while the panel is not key") }
    if session.card != nil && all.contains("중단") { found.append("ambiguous cancel on a card") }
    let microphones = pointer.compactMap { $0 as? LiveHoldControl }
    let canTalk = session.target != nil && session.phase != .working
    if microphones.count != 1 || microphones.first?.isEnabled != canTalk { found.append("wrong microphone availability") }
    if !canTalk || unverified {
        if microphones.first?.filled != false { found.append("primary mic while checking a result or no target") }
        for text in ["스페이스", "누르고 말하기", "새로 말하기"] where all.contains(text) { found.append("invites talk: \(text)") }
    }
    if !canTalk && !titles.contains("마이크 꺼짐") { found.append("disabled microphone not explained") }
    // A scroll card shows positions only; a money card never shows a percentage.
    if let card = session.card {
        if card.scroll != nil {
            for wrong in ["원으로", "번째 줄", "금액 입력", "페이지"] where all.contains(wrong) {
                found.append("scroll card shows \(wrong)")
            }
            // The large line keeps LiveCard.change's exact words.
            if !texts.contains(card.change) { found.append("scroll change not shown: \(card.change)") }
        } else {
            for wrong in ["%", "스크롤"] where all.contains(wrong) { found.append("money card shows \(wrong)") }
        }
    }
    if unverified {
        if !texts.contains(renderResultChip) { found.append("no result-check chip") }
        if let prior = session.unresolvedNotice, !texts.contains(prior.text) {
            found.append("previous result text is not visible")
        }
        if !texts.contains(renderResultCaption) || !texts.contains(where: { $0.contains(LiveNotice.noResend) }) {
            found.append("missing previous-window or no-resend instruction")
        }
        if microphones.first?.subdued != true { found.append("mic emphasized over check") }
        for wrong in ["대기", "끝남", "대상 없음"] where texts.contains(wrong) { found.append("plain chip over unverified result: \(wrong)") }
        for wrong in ["스페이스", "예: “"] where all.contains(wrong) { found.append("invites a repeat: \(wrong)") }
    } else {
        if texts.contains(renderResultChip) || all.contains(renderResultCaption) { found.append("result check without an unverified result") }
        // Idle says 대기, or 멈춤 over a refusal; the chip never reads the same for success and refusal.
        let idleChip = session.notice.tone == .warning ? "멈춤" : "대기"
        if session.phase == .idle, session.target != nil, !texts.contains(idleChip) { found.append("idle chip missing: \(idleChip)") }
        if session.phase == .finished {
            let chip = session.notice.tone == .success ? ["완료", "찾음", "번호 표시 중 · \(Int(LiveSession.marksLifetime))초"]
                : session.notice.tone == .warning ? ["멈춤"] : ["끝남"]
            if !chip.contains(where: texts.contains) { found.append("finished chip \(chip) missing") }
        }
    }
    // One coral fill on screen; the card's button is the only one while a card is up.
    let fills = pointer.filter { $0.filled && $0.isEnabled }
    if fills.count > 1 { found.append("\(fills.count) filled primaries: \(fills.map(\.title))") }
    if session.card != nil, fills.contains(where: { !($0 is LiveConfirmControl) }) { found.append("talk filled beside a card") }
    if session.card != nil, session.cardArmed, fills.count != 1 { found.append("armed card button not the primary") }
    if let control = confirms.first, !control.isEnabled, control.lockedSymbol == nil { found.append("locked card button without lock") }
    // The card names the whole target; nowhere else shows the bundle.
    let bundle = renderTarget().bundle
    if session.card != nil {
        if !all.contains("대상 Safari · \(bundle) · 창 번호 77") { found.append("card does not name the full target") }
        if !all.contains(session.cardArmed ? "이 카드는 취소돼요" : "잠시 잠겨 있어요") { found.append("card lock line missing") }
        if !buttons.contains(where: { $0.title == "취소" && $0.isEnabled }) { found.append("no cancel beside the card button") }
    } else {
        if all.contains(bundle) { found.append("bundle shown outside a card") }
        if buttons.contains(where: { $0.title == "취소" }) { found.append("card cancel without a card") }
    }
    // Suggestions only on a calm panel with a target; they never sit beside a card or a check.
    // After a survey answer they stand beside its transcript, naming only what it made possible.
    let offered = LiveController.suggestions(for: session)
    let suggestions = buttons.filter { offered.contains($0.title) }
    let survey: Bool = {
        switch session.notice {
        case .surveyCounted, .surveyMarked, .surveyMarksEnded: return true
        default: return false
        }
    }()
    let calm = !session.isBusy && !unverified && session.target != nil && session.notice.tone != .warning
        && (session.caption.isEmpty || survey) && !offered.isEmpty
    if calm != !suggestions.isEmpty { found.append("suggestions shown \(!suggestions.isEmpty), calm \(calm)") }
    if suggestions.count > LiveController.maxSuggestions { found.append("\(suggestions.count) suggestions") }
    if suggestions.contains(where: { !$0.title.isEmpty && $0.attributedTitle.size().width > $0.frame.width + 0.5 }) {
        found.append("suggestion title wider than its button")
    }
    for button in suggestions {
        let frame = button.convert(button.bounds, to: root)
        if frame.minX < 0 || frame.maxX > root.bounds.width - 8 { found.append("suggestion clipped: \(button.title) \(frame)") }
    }
    // A survey shows counts per role only: no total, and never a number badge it did not draw.
    if survey, all.contains("총") || all.contains("합계") { found.append("survey shows a total") }
    if case .surveyMarked(let answer, let shown) = session.notice, !shown.isEmpty {
        // Each drawn number whole ("1번, 5번"), exactly those, never "1 · 5".
        let drawn = "번호를 붙인 \(LiveSurvey.noun(answer.markKind ?? "button")) " + shown.map { "\($0)번" }.joined(separator: ", ")
        if !texts.contains(drawn) { found.append("drawn numbers not shown: \(drawn)") }
    }
    // No sentence twice.
    let lines = texts.filter { !$0.isEmpty }
    for line in Set(lines) where lines.filter({ $0 == line }).count > 1 { found.append("repeated text: \(line.prefix(30))") }
    // While a readback is awaited, or a result is unverified, the empty field
    // never offers an example to send; otherwise it shows a read-only one.
    let fields = renderVisible(root, NSTextField.self).filter(\.isEditable)
    let example = canTalk && !unverified
    if fields.first?.isEnabled != (session.target != nil) { found.append("input does not follow target availability") }
    if session.target == nil && fields.first?.placeholderString != "대상 지정 필요" { found.append("missing repin prompt") }
    let placeholder = fields.first?.placeholderString ?? ""
    if fields.count != 1 || placeholder.hasPrefix("예: ") != example {
        found.append("input placeholder \(fields.map { $0.placeholderString ?? "-" }), example wanted \(example)")
    }
    if !example, ["보내", "말해", "지시"].contains(where: placeholder.contains) {
        found.append("placeholder invites a new request: \(placeholder)")
    }
    // The card says it all: the notice line under it is gone while it is up.
    if let card = session.card, all.contains(LiveNotice.confirm(card.kind).text) { found.append("notice repeats the card") }
    // The placeholder is read whole: its beginning is never clipped off. The
    // rounded bezel draws inside its drawing rect, so keep renderFieldSlack spare.
    if let field = fields.first, let text = field.placeholderString, let font = field.font {
        let need = ceil((text as NSString).size(withAttributes: [.font: font]).width)
        let room = field.cell?.drawingRect(forBounds: field.bounds).width ?? field.bounds.width
        if need + renderFieldSlack > room { found.append("placeholder clipped: needs \(Int(need)) + \(Int(renderFieldSlack)) of \(Int(room)): \(text)") }
    }
    return found
}

// MARK: Audit

@MainActor func renderTexts(_ view: NSView) -> [String] {
    var out: [String] = []
    for sub in view.subviews where !sub.isHidden {
        if let field = sub as? NSTextField { out.append(field.stringValue) }
        else if let button = sub as? NSButton { out.append(button.title) }
        else if let control = sub as? LivePointerControl { out.append(control.title) }
        else { out += renderTexts(sub) }
    }
    return out
}

/// Layout problems of the rendered tree, one line each.
@MainActor func renderAudit(_ root: NSView, dark: Bool) -> [String] {
    var found: [String] = []
    let wanted: NSAppearance.Name = dark ? .darkAqua : .aqua
    func name(_ view: NSView) -> String {
        let text = (view as? NSTextField)?.stringValue ?? (view as? NSButton)?.title ?? (view as? LivePointerControl)?.title ?? ""
        return "\(type(of: view))" + (text.isEmpty ? "" : " '\(text.prefix(24))'")
    }
    func walk(_ view: NSView) {
        for sub in view.subviews where !sub.isHidden {
            let frame = sub.convert(sub.bounds, to: root)
            let label = name(sub)
            if frame.width > 0, frame.height > 0, !root.bounds.insetBy(dx: -0.5, dy: -0.5).contains(frame) {
                found.append("outside panel: \(label) \(frame)")
            }
            if sub.hasAmbiguousLayout { found.append("ambiguous layout: \(label)") }
            if sub.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) != wanted { found.append("wrong appearance: \(label)") }
            if let field = sub as? NSTextField, !field.stringValue.isEmpty, let cell = field.cell {
                let need = cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: field.bounds.width, height: 10_000))
                if need.height > field.bounds.height + 1 { found.append("text clipped vertically: \(label) needs \(need.height) has \(field.bounds.height)") }
                if !cell.wraps, field.intrinsicContentSize.width > field.bounds.width + 1, !field.isEditable {
                    found.append("text truncated: \(label)")
                }
            }
            if let control = sub as? LivePointerControl, control.intrinsicContentSize.width > frame.width + 0.5 {
                found.append("control title clipped: \(label)")
            }
            if let button = sub as? NSButton, button.intrinsicContentSize.width > frame.width + 0.5 {
                found.append("button clipped: \(label)")
            }
            if let stack = sub as? NSStackView {
                let shown = stack.arrangedSubviews.filter { !$0.isHidden && $0.frame.width > 0 && $0.frame.height > 0 }
                for (i, a) in shown.enumerated() {
                    for b in shown[(i + 1)...] {
                        let overlap = a.frame.intersection(b.frame)
                        if !overlap.isNull, overlap.width > 0.5, overlap.height > 0.5 {
                            found.append("overlap: \(name(a)) / \(name(b))")
                        }
                    }
                }
            }
            if !(sub is NSControl) { walk(sub) }
        }
    }
    walk(root)
    return found
}

// MARK: Drawing

@MainActor func renderBitmap(_ view: NSView, scale: Int = 2) -> NSBitmapImageRep? {
    let rect = view.bounds
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(rect.width) * scale,
                                     pixelsHigh: Int(rect.height) * scale, bitsPerSample: 8, samplesPerPixel: 4,
                                     hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                     bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
    rep.size = rect.size
    view.cacheDisplay(in: rect, to: rep)
    return rep
}

@MainActor func renderLuminance(_ rep: NSBitmapImageRep, x: Int, y: Int) -> (luma: CGFloat, alpha: CGFloat) {
    guard let color = rep.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) else { return (0, 0) }
    return (0.2126 * color.redComponent + 0.7152 * color.greenComponent + 0.0722 * color.blueComponent, color.alphaComponent)
}

// MARK: Key footnote

/// The same panel with its footnote as it reads while the panel is key (set
/// directly, nothing becomes key): one line with slack, Esc named, the stop
/// word matching the button, no talk offer while a readback is awaited or a
/// result is unverified, and nothing else moved or clipped. Restored after.
@MainActor func renderKeyHintAudit(_ controller: LiveController, surface: NSView, session: LiveSession) -> [String] {
    var found: [String] = []
    let before = controller.renderFrames(in: surface)
    let height = surface.fittingSize.height
    controller.renderKeyHint(true)
    surface.layoutSubtreeIfNeeded()
    let foot = controller.renderFootnote
    let text = foot.stringValue
    if let cell = foot.cell {
        let one = cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: 10_000, height: 10_000))
        if foot.bounds.height > one.height + 1 || one.width + renderFieldSlack > foot.bounds.width {
            found.append("key footnote not one line with slack: \(Int(one.width)) of \(Int(foot.bounds.width)): \(text)")
        }
    }
    if !text.contains("Esc") { found.append("key footnote without Esc: \(text)") }
    let unverified = !session.isBusy
        && (session.unresolvedNotice != nil || [LiveNotice.uncertain, .unknown, .dispatched, .scrollUnverified].contains(session.notice))
    let want = session.card != nil ? "취소" : session.phase == .working ? "확인 중단" : session.isBusy ? "중단" : "지우기"
    if !text.contains(want) || ["취소", "중단", "지우기"].contains(where: { !want.contains($0) && text.contains($0) }) {
        found.append("key footnote names the wrong stop: \(text)")
    }
    if (session.target == nil || session.phase == .working || unverified) && text.contains("스페이스") {
        found.append("key footnote offers talk: \(text)")
    }
    if session.target == nil && !unverified && !text.contains("대상 지정") { found.append("key footnote omits repin") }
    if unverified && !text.contains("안내와 입력만") { found.append("key footnote omits clear scope") }
    for wrong in ["승인", "확인 버튼", "Return으로 실행"] where text.contains(wrong) { found.append("key footnote approves: \(wrong)") }
    let after = controller.renderFrames(in: surface)
    if after.hold != before.hold || after.confirm != before.confirm || surface.fittingSize.height != height {
        found.append("key footnote moved the panel: \(before.hold) → \(after.hold)")
    }
    found += renderAudit(surface, dark: surface.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua)
        .map { "key: " + $0 }
    controller.renderKeyHint(false)
    surface.layoutSubtreeIfNeeded()
    return found
}

// MARK: Countdown

/// One card followed on the synthetic clock: locked, then 30, 10 and 1 seconds
/// left, at every panel width. The panel, the card, its buttons and the talk
/// control keep their frames; only the lock line's words and ink change, on
/// one whole line, and the warning ink appears only in the last ten seconds.
@MainActor func renderCountdownAudit() -> [String] {
    var found: [String] = []
    struct Step { let name: String; let remaining: Int?; let armed: Bool; let urgent: Bool }
    let steps = [Step(name: "locked", remaining: 30, armed: false, urgent: false),
                 Step(name: "30", remaining: 30, armed: true, urgent: false),
                 Step(name: "10", remaining: 10, armed: true, urgent: true),
                 Step(name: "1", remaining: 1, armed: true, urgent: true)]
    for width in [LiveController.width, 400, LiveController.compactWidth] as [CGFloat] {
        for dark in [false, true] {
            let h = Harness()
            h.target = .success(renderTarget())
            let controller = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
            let panel = controller.renderPreviewMount(h.session)
            let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)!
            panel.appearance = appearance
            renderCard(h, armed: false)
            controller.renderUseWidth(width)
            var layouts: [String: [NSRect]] = [:]
            var others: [String: [String]] = [:]
            var clock: TimeInterval = 0.1   // the card's age, as renderCard leaves it locked
            h.advance(0.1)
            for step in steps {
                // 30 s left means just armed; 10 and 1 mean half a second into that second.
                let age = step.armed ? (step.remaining == 30 ? LiveSession.cardArmDelay + 0.05
                                         : LiveSession.cardLifetime - Double(step.remaining ?? 0) + 0.5) : clock
                if age > clock { h.advance(age - clock); clock = age }
                // Each tick renders again; keep the width as a narrow screen would.
                controller.renderUseWidth(width)
                guard let surface = panel.contentView else { return ["no content view"] }
                surface.layoutSubtreeIfNeeded()
                panel.setContentSize(NSSize(width: width, height: max(120, surface.fittingSize.height)))
                surface.layoutSubtreeIfNeeded()
                let tag = "\(Int(width)) \(dark ? "dark" : "light") \(step.name)"
                let lock = controller.renderLockLine
                if h.session.cardRemainingSeconds != step.remaining || h.session.cardArmed != step.armed {
                    found.append("\(tag): remaining \(String(describing: h.session.cardRemainingSeconds)) armed \(h.session.cardArmed)")
                }
                if h.channel.log.contains(where: { $0.hasPrefix("confirm") }) { found.append("\(tag): confirm sent by time") }
                if let remaining = step.remaining, !lock.stringValue.contains("\(remaining)초") {
                    found.append("\(tag): lock line '\(lock.stringValue)'")
                }
                // One whole line: as tall as the same words unbounded, and as wide as they need.
                if let cell = lock.cell {
                    let one = cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: 10_000, height: 10_000))
                    if lock.bounds.height > one.height + 1 { found.append("\(tag): lock line wraps '\(lock.stringValue)'") }
                    if one.width + renderFieldSlack > lock.bounds.width { found.append("\(tag): lock line has no slack \(one.width) of \(lock.bounds.width)") }
                }
                // Warning ink only in the last seconds; never coral, never motion.
                let ink = renderSRGB(lock.textColor ?? .labelColor, appearance)
                let warning = renderSRGB(LiveController.renderWarningInk, appearance)
                let warned = abs(ink.r - warning.r) < 0.01 && abs(ink.g - warning.g) < 0.01 && abs(ink.b - warning.b) < 0.01
                if warned != step.urgent { found.append("\(tag): warning ink \(warned)") }
                let frames = controller.renderFrames(in: surface)
                let card = controller.renderCardView
                layouts[step.name] = [surface.bounds, card.convert(card.bounds, to: surface), lock.convert(lock.bounds, to: surface),
                                      frames.confirm, frames.cancel ?? .zero, frames.hold]
                // Nothing else on the panel changes with the clock.
                others[step.name] = renderTexts(surface).filter { $0 != lock.stringValue }
                if panel.isVisible { found.append("\(tag): window visible") }
            }
            let first = layouts["locked"] ?? []
            for (name, frames) in layouts where frames != first { found.append("\(Int(width)) \(dark ? "dark" : "light") \(name): frames moved \(frames) vs \(first)") }
            let words = others["30"] ?? []
            for (name, texts) in others where name != "locked" && texts != words {
                found.append("\(Int(width)) \(name): other text changed \(Set(texts).symmetricDifference(words))")
            }
            controller.close()
        }
    }
    return found
}

// MARK: Run

@MainActor func renderRun() -> Int32 {
    let args = CommandLine.arguments
    guard let flag = args.firstIndex(of: "--output"), flag + 1 < args.count else {
        print("usage: render --output <new-dir>"); return 2
    }
    let output = URL(fileURLWithPath: args[flag + 1], isDirectory: true)
    if let index = args.firstIndex(of: "--compact-width") {
        guard index + 1 < args.count, let value = Double(args[index + 1]),
              value >= Double(LiveController.compactWidth), value < Double(LiveController.roomyWidth) else {
            print("--compact-width takes \(Int(LiveController.compactWidth))..<\(Int(LiveController.roomyWidth))"); return 2
        }
        RenderWidth.compact = CGFloat(value)
    }
    // Needs a logged-in GUI session for AppKit text drawing; nothing is shown.
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)

    var report: [[String: Any]] = []
    var problems = 0
    // The audit must catch a deliberately broken layout, or its silence means nothing.
    do {
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 100, height: 40))
        let squeezed = NSTextField(wrappingLabelWithString: String(repeating: "금액 ", count: 30))
        squeezed.frame = NSRect(x: 4, y: 4, width: 60, height: 14)
        let outside = NSView(frame: NSRect(x: 90, y: 30, width: 30, height: 30))
        root.addSubview(squeezed); root.addSubview(outside)
        let caught = renderAudit(root, dark: false)
        if !caught.contains(where: { $0.hasPrefix("text clipped") }) || !caught.contains(where: { $0.hasPrefix("outside panel") }) {
            problems += 1; print("FINDING audit self-check missed a broken layout: \(caught)")
        }
        // R2's coral status words on the light canvas (2.6:1) must be caught; the same words in ink must not.
        let light = NSAppearance(named: .aqua)!
        let coralWords = NSTextField(labelWithString: "확인 필요")
        coralWords.textColor = NSColor(srgbRed: 250/255, green: 107/255, blue: 59/255, alpha: 1)
        root.subviews = [coralWords]
        let weak = renderContrastAudit(root, appearance: light)
        coralWords.textColor = .labelColor
        let fine = renderContrastAudit(root, appearance: light)
        if weak.isEmpty || !fine.isEmpty { problems += 1; print("FINDING contrast self-check: \(weak) / \(fine)") }
    }
    // The width rule: full on a roomy screen, never wider than the screen, never under 360.
    for (visible, want) in [(2560.0, 560.0), (584.0, 560.0), (583.0, 559.0), (424.0, 400.0), (300.0, 360.0)] as [(CGFloat, CGFloat)]
        where LiveController.panelWidth(visibleWidth: visible) != want {
        problems += 1; print("FINDING panel width for \(visible): \(LiveController.panelWidth(visibleWidth: visible)), want \(want)")
    }
    for finding in renderCountdownAudit() { problems += 1; print("FINDING countdown: \(finding)") }
    /// Talk control's distance from the panel bottom, per width: it must not move between states.
    var talkBottom: [CGFloat: Set<CGFloat>] = [:]
    let compactScenes = Set(renderCompactScenes)
    for scene in renderScenes() {
        for width in compactScenes.contains(scene.name) ? [LiveController.width, RenderWidth.compact] : [LiveController.width] {
        for dark in [false, true] {
            let h = Harness()
            h.target = .success(renderTarget())
            let controller = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
            let panel = controller.renderPreviewMount(h.session)
            let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)!
            panel.appearance = appearance
            renderSceneFindings = []
            scene.build(h)
            controller.renderUseWidth(width)
            guard let surface = panel.contentView else { print("no content view"); return 1 }
            surface.layoutSubtreeIfNeeded()
            // Same size rule as LiveController.place, without reading screens.
            panel.setContentSize(NSSize(width: width, height: max(120, surface.fittingSize.height)))
            surface.layoutSubtreeIfNeeded()
            surface.displayIfNeeded()

            var findings = renderAudit(surface, dark: dark) + renderSceneFindings
            findings += renderContrastAudit(surface, appearance: appearance)
            let frames = controller.renderFrames(in: surface)
            talkBottom[width, default: []].insert(frames.hold.minY.rounded())
            if scene.card {
                // A deliberate target: big enough, apart from talk, with cancel beside it.
                if frames.confirm.width < 120 || frames.confirm.height < 32 { findings.append("card button small: \(frames.confirm.size)") }
                if frames.confirm.minY - frames.hold.maxY < 40 { findings.append("card button near talk: \(frames.confirm.minY - frames.hold.maxY)") }
                if let cancel = frames.cancel {
                    let gap = frames.confirm.minX - cancel.maxX
                    if abs(cancel.midY - frames.confirm.midY) > 1 || gap < 16 || gap > 24 { findings.append("cancel not beside the card button: \(cancel)") }
                } else {
                    findings.append("no card cancel")
                }
            }
            let texts = renderTexts(surface).joined(separator: "\n")
            for text in scene.expect where !texts.contains(text) { findings.append("missing text: \(text.prefix(40))") }
            for text in scene.forbid where texts.contains(text) { findings.append("misleading text: \(text.prefix(40))") }
            if (h.session.card != nil) != scene.card { findings.append("session card: \(h.session.card != nil)") }
            if renderCardShown(surface) != scene.card { findings.append("confirm button visible: \(!scene.card)") }
            if let busy = scene.busy, h.session.isBusy != busy { findings.append("session busy: \(h.session.isBusy)") }
            findings += renderControlAudit(surface, session: h.session)
            // The footnote stays one line, so the talk control above it never moves.
            let foot = controller.renderFootnote
            if !foot.isHiddenOrHasHiddenAncestor, let cell = foot.cell {
                let one = cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: 10_000, height: 10_000))
                if foot.bounds.height > one.height + 1 || one.width + renderFieldSlack > foot.bounds.width {
                    findings.append("footnote not one line with slack: \(Int(one.width)) of \(Int(foot.bounds.width)): \(foot.stringValue)")
                }
            }
            if surface.bounds.width != width { findings.append("panel width \(surface.bounds.width)") }
            if surface.bounds.height > 640 { findings.append("panel too tall: \(surface.bounds.height)") }
            if panel.isVisible || app.windows.contains(where: \.isVisible) { findings.append("a window became visible") }

            let compact = width != LiveController.width
            let file = "\(scene.name)\(compact ? "-compact" : "")-\(dark ? "dark" : "light").png"
            if let rep = renderBitmap(surface), let png = rep.representation(using: .png, properties: [:]) {
                // Canvas just inside the left edge, half way down.
                let canvas = renderLuminance(rep, x: 8, y: rep.pixelsHigh / 2)
                if canvas.alpha < 0.9 { findings.append("canvas not drawn") }
                else if dark ? canvas.luma > 0.3 : canvas.luma < 0.8 { findings.append("canvas brightness \(canvas.luma)") }
                do { try png.write(to: output.appendingPathComponent(file)) } catch { findings.append("write failed") }
            } else {
                findings.append("bitmap failed")
            }
            findings += renderKeyHintAudit(controller, surface: surface, session: h.session)
            // After the picture: each shown suggestion only fills the field. Nothing
            // is sent, nothing starts, no card appears, the microphone stays closed.
            let shown = controller.renderSuggestButtons.filter { !$0.isHiddenOrHasHiddenAncestor && $0.isEnabled }
            for (index, button) in shown.enumerated() {
                let sent = h.channel.log, heard = h.speech.log, phase = h.session.phase
                let filled = controller.renderSuggest(index)
                if filled != button.title { findings.append("suggestion filled '\(filled)', want '\(button.title)'") }
                if h.channel.log != sent || h.speech.log != heard || h.session.phase != phase || h.session.card != nil {
                    findings.append("suggestion did more than fill: \(h.channel.log.suffix(2)) \(h.session.phase)")
                }
            }
            problems += findings.count
            report.append(["scene": scene.name, "appearance": dark ? "dark" : "light", "file": file, "card": scene.card,
                           "busy": h.session.isBusy, "tone": "\(h.session.notice.tone)", "compact": compact,
                           "suggestions": shown.map(\.title),
                           "size": [surface.bounds.width, surface.bounds.height], "findings": findings])
            for finding in findings { print("FINDING \(file): \(finding)") }
            controller.close()
        }
        }
    }
    for (width, bottoms) in talkBottom where bottoms.count != 1 {
        problems += 1; print("FINDING talk control moves between states at width \(width): \(bottoms.sorted())")
    }
    let manifest: [String: Any] = ["activation_policy": app.activationPolicy() == .prohibited ? "prohibited" : "other",
                                   "visible_windows": app.windows.filter(\.isVisible).count, "images": report]
    if let data = try? JSONSerialization.data(withJSONObject: manifest, options: [.prettyPrinted, .sortedKeys]) {
        try? data.write(to: output.appendingPathComponent("report.json"))
    }
    if app.activationPolicy() != .prohibited { problems += 1; print("FINDING activation policy changed") }
    print(problems == 0 ? "live-panel-render-pass \(report.count)" : "live-panel-render-findings \(problems)")
    return problems == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { renderRun() })
