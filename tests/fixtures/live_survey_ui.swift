// Headless checks of the menu side of the read-only screen survey: the
// closed answer shape, counts and numbers as shown, which numbers were really
// drawn, the 5 s end, clearing on every invalidation, stale answers dropped,
// and suggestions that only name what the answer made possible. Compiled
// after the stubs of live_controller_check.swift (up to its run()) with the
// real LiveController.swift. Nothing here draws, opens a window, reads the
// window server, launches a process or touches the microphone.
//
//   --suggestions   prints every suggestion the panel can offer after a
//                   survey answer, one per line, for the Python grammar check.

/// What the stub overlay draws for a marks request; the real overlay decides by
/// occlusion. Every call is recorded.
@MainActor enum SurveyStub {
    static var draw: ([[Int]]) -> [Int] = { rows in rows.map { $0[0] } }
    static var calls: [[[Int]]] = []
}

extension LiveOverlay {
    /// Witness of LiveOverlayDriving.showMarks for the stub, like the real overlay's own method.
    @discardableResult
    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int] {
        SurveyStub.calls.append(marks)
        return SurveyStub.draw(marks)
    }
}

let surveyWindow = CGRect(x: 0, y: 0, width: 800, height: 600)
let surveyCounts: [String: Int] = ["button": 5, "link": 2, "search": 1, "text": 3, "checkbox": 0, "radio": 0, "popup": 1]
let surveyRows = [[1, 10, 10, 80, 24], [2, 100, 10, 80, 24], [3, 190, 10, 80, 24], [5, 10, 60, 80, 24]]

func surveyReply(_ reason: String = "survey_counted", state: String = "surveyed", kind: String? = "survey",
                 counts: [String: Int]? = surveyCounts, ordered: [String]? = ["button", "search", "text", "popup"],
                 markKind: String? = nil, marks: [[Int]]? = nil, window: CGRect? = surveyWindow,
                 target: CGRect? = nil, token: String? = nil, label: String? = nil) -> LiveReply {
    var made = LiveReply(state: state, reason: reason, kind: kind, token: token, label: label, amount: nil, previous: nil,
                         row: nil, windowFrame: window, targetFrame: target, number: nil)
    made.surveyCounts = counts
    made.surveyOrdered = ordered
    made.markKind = markKind
    made.marks = marks
    return made
}

func markedReply(rows: [[Int]] = surveyRows, kind: String = "button", counts: [String: Int] = surveyCounts,
                 ordered: [String] = ["button", "search", "text", "popup"]) -> LiveReply {
    surveyReply("survey_marked", counts: counts, ordered: ordered, markKind: kind, marks: rows)
}

func plainSurvey(_ state: String, _ reason: String) -> LiveReply {
    surveyReply(reason, state: state, counts: nil, ordered: nil, window: nil)
}

@MainActor func surveyed(_ text: String = "이 화면에 뭐가 있어?", _ answer: LiveReply? = surveyReply(),
                         draw: @escaping ([[Int]]) -> [Int] = { rows in rows.map { $0[0] } }) -> Harness {
    SurveyStub.draw = draw
    SurveyStub.calls = []
    let h = Harness()
    h.session.pin()
    h.session.submit(text)
    if let answer { h.channel.reply(answer) }
    return h
}

@MainActor func marked(draw: @escaping ([[Int]]) -> [Int] = { rows in rows.map { $0[0] } }, rows: [[Int]] = surveyRows) -> Harness {
    surveyed("버튼에 번호 붙여줘", markedReply(rows: rows), draw: draw)
}

@MainActor func nothingSent(_ h: Harness) -> Bool {
    h.channel.log.allSatisfy { !$0.hasPrefix("confirm") && !$0.hasPrefix("reference") } && h.session.card == nil
}

@MainActor func surveyRun() -> Int32 {
    if CommandLine.arguments.contains("--suggestions") {
        var lines: Set<String> = []
        for role in LiveSurvey.roles {
            var counts = Dictionary(uniqueKeysWithValues: LiveSurvey.roles.map { ($0, 0) })
            counts[role] = 12
            let h = surveyed(surveyCounts: counts, role: role)
            lines.formUnion(LiveController.suggestions(for: h.session))
            for n in 1...11 {
                let rows = [[n, 10, 10, 40, 20], [n + 1, 10, 100, 40, 20]]
                let m = surveyed("\(LiveSurvey.noun(role))에 번호 붙여줘",
                                 markedReply(rows: rows, kind: role, counts: counts, ordered: [role]))
                if !m.session.showsMarks { print("FAIL marks for \(role) \(n)"); return 1 }
                lines.formUnion(LiveController.suggestions(for: m.session))
            }
        }
        lines.formUnion(LiveController.suggestions)
        for line in lines.sorted() { print(line) }
        return 0
    }

    // The closed shape, re-checked here.
    check(LiveSurvey(surveyReply()) != nil && LiveSurvey(markedReply()) != nil, "valid shapes")
    check(LiveSurvey(markedReply())?.requested == [1, 2, 3, 5], "requested numbers kept, nothing else")
    var badCounts = surveyCounts; badCounts["slider"] = 1
    var missing = surveyCounts; missing.removeValue(forKey: "radio")
    var tooMany = surveyCounts; tooMany["link"] = 201
    var negative = surveyCounts; negative["link"] = -1
    let refused: [(String, LiveReply)] = [
        ("extra role", surveyReply(counts: badCounts)), ("missing role", surveyReply(counts: missing)),
        ("count over 200", surveyReply(counts: tooMany)), ("negative count", surveyReply(counts: negative)),
        ("no counts", surveyReply(counts: nil)), ("no ordered", surveyReply(ordered: nil)),
        ("ordered zero role", surveyReply(ordered: ["button", "radio"])),
        ("ordered out of order", surveyReply(ordered: ["search", "button"])),
        ("ordered twice", surveyReply(ordered: ["button", "button"])),
        ("counted with mark kind", surveyReply(markKind: "button")),
        ("counted with marks", surveyReply(marks: surveyRows)),
        ("marked without marks", surveyReply("survey_marked", markKind: "button")),
        ("marked kind not ordered", markedReply(kind: "link")),
        ("other reason", surveyReply("survey_ok")),
        ("no marks", markedReply(rows: [])),
        ("number zero", markedReply(rows: [[0, 10, 10, 40, 20]])),
        ("number above count", markedReply(rows: [[6, 10, 10, 40, 20]])),
        ("not increasing", markedReply(rows: [[2, 10, 10, 40, 20], [1, 100, 10, 40, 20]])),
        ("four ints", markedReply(rows: [[1, 10, 10, 40]])),
        ("thin", markedReply(rows: [[1, 10, 10, 3, 20]])),
        ("outside window", markedReply(rows: [[1, 790, 10, 40, 20]])),
        ("overlapping", markedReply(rows: [[1, 10, 10, 40, 20], [2, 30, 15, 40, 20]])),
        ("thirteen", markedReply(rows: (1...13).map { [$0, 10, $0 * 40, 30, 20] },
                                 counts: surveyCounts.merging(["button": 20]) { $1 })),
        ("target frame", surveyReply(target: CGRect(x: 1, y: 1, width: 10, height: 10))),
        ("token", surveyReply(token: token)), ("label", surveyReply(label: "버튼")),
        ("no window", surveyReply(window: nil)), ("other kind", surveyReply(kind: "locate")),
        ("other state", surveyReply(state: "located")),
    ]
    for (name, made) in refused { check(LiveSurvey(made) == nil, "shape refused: \(name)") }
    var scrolled = surveyReply(); scrolled.direction = "down"
    check(LiveSurvey(scrolled) == nil, "shape refused: scroll field")
    check(LiveSurvey(markedReply(rows: (1...12).map { [$0, 10, $0 * 40, 30, 20] },
                                 counts: surveyCounts.merging(["button": 200]) { $1 }))?.beyondMarks == true, "12 of 200")

    // Counts: each role on its own, most important first, never a sum.
    let c = surveyed()
    check(c.session.notice == .surveyCounted(LiveSurvey(surveyReply())!) && c.session.phase == .finished, "counted")
    check(nothingSent(c) && c.overlay.shown.isEmpty && SurveyStub.calls.isEmpty, "a count draws nothing and sends nothing")
    let counted = LiveSurvey(surveyReply())!
    check(counted.countLine == "버튼 5개 · 링크 2개 · 검색창 1개 · 입력칸 3개 · 팝업 버튼 1개", "count line \(counted.countLine)")
    let text = c.session.notice.text
    check(text.contains("‘첫 번째 버튼 찾아줘’") && text.contains("새로 읽어"), "next step names an orderable role: \(text)")
    check(text.contains("링크는 순서를 정할 수 없어") && text.contains("입력칸 수에는 검색창도"), "unordered and overlap explained")
    for total in ["12개", "총", "모두 합"] { check(!text.contains(total) && !counted.countLine.contains(total), "no sum: \(total)") }
    check(LiveController.suggestions(for: c.session) == ["첫 번째 버튼 찾아줘", "버튼에 번호 붙여줘"], "counted suggestions")
    check(c.session.notice.tone == .success && !c.session.showsMarks, "counted tone")
    let zero = surveyed("이 화면에 뭐가 있어?", surveyReply(counts: surveyCounts.mapValues { _ in 0 }, ordered: []))
    check(zero.session.notice.tone == .neutral && zero.session.notice.text.contains("찾지 못했어요"), "all zero")
    check(LiveController.suggestions(for: zero.session).isEmpty, "no suggestion without an orderable role")
    let none = surveyed("이 화면에 뭐가 있어?", surveyReply(ordered: []))
    check(none.session.notice.text.contains("순서를 정할 수 있는 종류가 없어요"), "nothing orderable said")
    check(LiveController.suggestions(for: none.session).isEmpty, "no ordinal suggestion when nothing is orderable")

    // Marks: drawn, left out and never targetable, each said apart.
    let m = marked()
    check(SurveyStub.calls == [surveyRows], "rows handed to the overlay once, as received")
    check(m.session.notice == .surveyMarked(LiveSurvey(markedReply())!, shown: [1, 2, 3, 5]), "all drawn")
    check(m.session.notice.text.contains("4번은 꺼져 있거나") && !m.session.notice.text.contains("가려지거나")
          && !m.session.notice.text.contains("빠진"), "gap explained")
    check(m.session.notice.text.contains("5초") && m.session.showsMarks && m.session.focus != nil, "marks up for 5 s")
    check(LiveController.suggestions(for: m.session) == ["첫 번째 버튼 찾아줘", "두 번째 버튼 찾아줘"], "drawn numbers only")
    check(nothingSent(m) && m.session.phase == .finished && !m.session.isBusy, "marks send nothing")
    let partial = marked(draw: { _ in [1, 5] })
    check(partial.session.notice == .surveyMarked(LiveSurvey(markedReply())!, shown: [1, 5]), "partial drawn")
    check(partial.session.notice.text.contains("2번, 3번은 가려지거나 겹쳐서") && !partial.session.notice.text.contains("·"),
          "suppressed named: \(partial.session.notice.text)")
    check(LiveController.suggestions(for: partial.session) == ["첫 번째 버튼 찾아줘", "다섯 번째 버튼 찾아줘"], "partial suggestions")
    let extra = marked(draw: { _ in [1, 4, 7] })
    check(extra.session.notice == .surveyMarked(LiveSurvey(markedReply())!, shown: [1]), "only requested numbers count")
    let empty = marked(draw: { _ in [] })
    check(empty.session.notice == .surveyMarked(LiveSurvey(markedReply())!, shown: []) && empty.session.notice.tone == .warning,
          "nothing drawn is a warning")
    check(empty.session.notice.text.contains("하나도") && !empty.session.showsMarks && empty.overlay.clears > 0
          && empty.session.focus == nil, "nothing drawn: nothing claimed")
    check(LiveController.suggestions(for: empty.session).isEmpty, "no number suggestion when none drawn")
    let many = surveyed("버튼에 번호 붙여줘", markedReply(rows: (1...12).map { [$0, 10, $0 * 40, 30, 20] },
                                                   counts: surveyCounts.merging(["button": 40]) { $1 }))
    check(many.session.notice.text.contains("13번째부터는"), "over twelve said")

    // The 5 s end: no stale statement, overlay cleared.
    let timed = marked()
    timed.advance(LiveSession.marksLifetime - 0.1)
    check(timed.session.showsMarks, "still up before 5 s")
    let clears = timed.overlay.clears
    timed.advance(0.2)
    check(timed.session.notice == .surveyMarksEnded(LiveSurvey(markedReply())!, shown: [1, 2, 3, 5]), "ended at 5 s")
    check(!timed.session.showsMarks && timed.overlay.clears > clears, "cleared at 5 s")
    check(timed.session.notice.text.hasPrefix("번호 표시가 끝났어요") && !timed.session.notice.text.contains("5초 동안"), "no stale claim")
    check(LiveController.suggestions(for: timed.session) == ["첫 번째 버튼 찾아줘", "두 번째 버튼 찾아줘"], "ended suggestions re-read")

    // Every invalidation clears the marks at once.
    let invalidations: [(String, @MainActor (Harness) -> Void)] = [
        ("typing", { $0.session.textEdited() }), ("takeover", { $0.session.externalTakeover() }),
        ("stop-all", { $0.session.runtimeStopAll() }), ("stop", { $0.session.stop() }), ("repin", { $0.session.pin() }),
        ("talk", { $0.session.pressBegan() }), ("close", { $0.session.close() }),
        ("new command", { $0.session.submit("두 번째 버튼 찾아줘") }),
        ("other app", { $0.session.appActivated(pid: 99) }), ("space", { $0.session.spaceChanged() }),
    ]
    for (name, invalidate) in invalidations {
        let x = marked()
        let before = x.overlay.clears
        invalidate(x)
        check(!x.session.showsMarks && x.overlay.clears > before, "\(name) clears marks")
        if case .surveyMarked = x.session.notice { check(false, "\(name) still says marks are shown") }
        x.advance(LiveSession.marksLifetime + 1)
        if case .surveyMarked = x.session.notice { check(false, "\(name) then time: marks claimed") }
    }
    // An older end never touches a newer answer.
    let again = marked()
    again.advance(2)
    again.session.textEdited()
    again.session.submit("버튼에 번호 붙여줘")
    again.channel.reply(markedReply())
    again.advance(3.5)
    check(again.session.showsMarks, "older end left the new marks alone")
    again.advance(2)
    check(!again.session.showsMarks, "the new marks end on their own time")
    // The next command re-reads: it is sent as words, with nothing attached.
    let next = marked()
    next.session.submit("두 번째 버튼 찾아줘")
    check(next.channel.log.last == "final 두 번째 버튼 찾아줘" && nothingSent(next), "next command carries nothing of the survey")

    // Stale and mismatched answers never show.
    let late = surveyed("버튼에 번호 붙여줘", nil)
    late.session.stop()
    late.channel.reply(markedReply(), from: 0)
    check(late.session.notice == .stopped && SurveyStub.calls.isEmpty, "late answer after stop dropped")
    let older = surveyed("버튼에 번호 붙여줘", nil)
    older.session.submit("이 화면에 뭐가 있어?")
    older.channel.reply(markedReply(), from: 0)
    check(older.session.phase == .thinking && SurveyStub.calls.isEmpty, "answer of an older command dropped")
    let mismatched: [(String, String, LiveReply)] = [
        ("counts for a numbers request", "버튼에 번호 붙여줘", surveyReply()),
        ("numbers for a counts request", "이 화면에 뭐가 있어?", markedReply()),
        ("survey for a scroll", "아래로 조금 스크롤해 줘", surveyReply()),
        ("survey fields on located", "검색창 어디야?",
         { var r = reply("located", reason: "target_located", kind: "locate", frames: true); r.surveyCounts = surveyCounts; return r }()),
        ("survey kind on located", "검색창 어디야?", reply("located", reason: "target_located", kind: "survey", frames: true)),
        ("survey kind on preview", "검색창 어디야?", reply("preview", kind: "survey")),
        ("bad shape", "이 화면에 뭐가 있어?", surveyReply(counts: missing)),
    ]
    for (name, said, answer) in mismatched {
        let x = surveyed(said, answer)
        check(x.session.notice == .protocolError && SurveyStub.calls.isEmpty && nothingSent(x), "\(name): \(x.session.notice)")
    }
    let afterCard = Harness()
    afterCard.card()
    afterCard.channel.reply(surveyReply())
    check(afterCard.session.notice == .protocolError && afterCard.session.card == nil, "no survey beside a card")

    // Voice: words taken back are never answered with numbers.
    SurveyStub.calls = []
    let v = Harness()
    v.session.pin(); v.session.pressBegan(); v.speech.receive?(.listening)
    v.speech.receive?(.partial("버튼에 번호 붙이지 마"))
    v.speech.receive?(.final("버튼에 번호 붙여줘"))
    v.channel.reply(markedReply())
    check(v.session.notice == .voiceDoubt(.lostWords) && SurveyStub.calls.isEmpty, "lost negation vetoes the marks")
    let spoken = Harness()
    spoken.session.pin(); spoken.session.pressBegan(); spoken.speech.receive?(.listening)
    spoken.speech.receive?(.partial("버튼에 번호"))
    spoken.speech.receive?(.final("버튼에 번호 붙여줘"))
    spoken.channel.reply(markedReply())
    check(spoken.session.showsMarks && SurveyStub.calls.count == 1, "clean voice marks")

    // Refusals: specific, and a scroll-free next step.
    for (reason, words) in [("snapshot_incomplete", "다 읽지 못해"), ("survey_none", "번호를 붙일 수 있는 항목이 없어요"),
                            ("survey_order_unclear", "순서를 정할 수 없어요"), ("negated", "하지 말라는")] {
        let x = surveyed("버튼에 번호 붙여줘", plainSurvey("held", reason))
        check(x.session.notice == .surveyHeld(reason) && x.session.notice.text.contains(words), "held \(reason): \(x.session.notice.text)")
        check(x.session.notice.tone == .warning && SurveyStub.calls.isEmpty && !x.session.showsMarks, "\(reason) draws nothing")
        check(!x.session.notice.text.contains("바꾸지 않았어요") || reason == "negated", "\(reason) does not talk of changes")
    }
    let roleless = surveyed("2번 어디야?", reply("held", reason: "number_without_role", kind: "hold"))
    check(roleless.session.notice.text.contains("기억하지 않아요") && roleless.session.notice.text.contains("‘두 번째 버튼 찾아줘’"),
          "a number without its role explained")

    // Counts as the runtime gives them: its cap (min(n, 200)) reads as "or more", nothing renumbered.
    let capped = LiveSurvey(surveyReply(counts: surveyCounts.merging(["button": 200, "link": 199]) { $1 }))!
    check(capped.countLine == "버튼 200개 이상 · 링크 199개 · 검색창 1개 · 입력칸 3개 · 팝업 버튼 1개",
          "cap said as at least: \(capped.countLine)")
    check(capped.spokenCounts.hasPrefix("버튼 200개 이상, 링크 199개"), "spoken cap")
    check(LiveSurvey.numbers([2, 3]) == "2번, 3번" && LiveSurvey.numbers([12]) == "12번", "numbers whole")

    // Clarification without a money example; an ambiguous control is not a row.
    let clarify = LiveNotice.held("needs_clarification").text
    check(clarify.contains("어디야?") && !clarify.contains("원") && !clarify.contains("바꿔"), "clarify read-only: \(clarify)")
    check(LiveNotice.held("row_required").text.contains("줄") && LiveNotice.held("row_required").text != clarify, "row apart")
    check(!clarify.contains("알아듣지") && !clarify.contains("‘이 화면에") && clarify.components(separatedBy: "어디야?").count == 2,
          "clarify blames no hearing, one example: \(clarify)")

    // Refused by local Live: said as unsupported, not misheard; no agent got it; codes never echoed.
    let refusals = ["unsupported_intent", "unknown_flow", "undo_unsupported", "flow_unsupported", "live_unsupported"]
    var refusalTexts = Set<String>()
    for code in refusals {
        let text = LiveNotice.held(code).text
        refusalTexts.insert(text)
        check(text.contains("로컬 라이브") || code == "unknown_flow", "\(code) names local Live: \(text)")
        check(text.hasSuffix(LiveNotice.noAgent) && text.contains("않았어요"), "\(code) says nothing ran, no agent: \(text)")
        check(!text.contains("알아듣") && !text.contains("못 들") && !text.contains("다시 말해"), "\(code) blames no hearing: \(text)")
        check(!text.contains(code) && !text.contains("_") && !text.contains("버튼을 누르") && !text.contains("연결"),
              "\(code) no code echo, no promise: \(text)")
        check(LiveNotice.error(code).text == text, "\(code) same as error")
    }
    check(refusalTexts.count == refusals.count, "each refusal worded apart")
    let unknownFlow = LiveNotice.held("unknown_flow").text
    check(unknownFlow.contains("저장된 Flow") && unknownFlow.contains("이름을 그대로"), "unknown flow asks for exact name: \(unknownFlow)")
    check(unknownFlow != LiveNotice.held("flow_unavailable").text, "unknown flow apart from unavailable")
    for odd in ["unsupported_intent ", "Unknown_flow", "unknown_flows", "unsupported_x", "<script>", "secret_name_123"] {
        let text = LiveNotice.held(odd).text
        check(!text.contains(odd) && !text.contains(LiveNotice.noAgent), "unknown code \(odd) not echoed nor refused-as-local")
    }
    check(LiveNotice.held("negated").text.contains("하지 말라는") && LiveNotice.held("submit_forbidden").text.contains("확인 카드"),
          "other safety reasons unchanged")
    check(LiveNotice.held("target_ambiguous").text.contains("번호 붙여줘")
          && LiveNotice.held("rows_ambiguous").text != LiveNotice.held("target_ambiguous").text, "ambiguous control wording")
    check(LiveNotice.held("scroll_unit_required").text.contains("‘아래로 조금 스크롤해 줘’"), "scroll unit example")

    if failures == 0 { print("live-survey-ui-pass") }
    return failures == 0 ? 0 : 1
}

/// One counted survey where `role` alone can be named by ordinal.
@MainActor func surveyed(surveyCounts counts: [String: Int], role: String) -> Harness {
    surveyed("이 화면에 뭐가 있어?", surveyReply(counts: counts, ordered: [role]))
}

exit(MainActor.assumeIsolated { surveyRun() })
