// Headless checks for setup/LiveAgentSession.swift with a fake speech driver and a
// fake transport that only records requests. Built by tests/test_live_agent_session.py
// together with LiveText, LiveSpeechDriving, LiveSpeechEvent and LiveSpeechReason taken
// verbatim from the real sources. No window, microphone, process, Tend or network.
import Foundation

nonisolated(unsafe) var failures = 0  // main-actor fixture
@MainActor func check(_ condition: @autoclosure () -> Bool, _ name: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(name)") }
}

/// Ends the run at once instead of waiting on something that never comes.
func bail(_ message: String, line: Int = #line) -> Never {
    print("FAIL line \(line): \(message)")
    exit(1)
}

// A failed expectation must never hang the run: the test harness times out at 120 s.
Thread.detachNewThread {
    Thread.sleep(forTimeInterval: 110)
    print("FAIL: fixture did not finish within 110 s")
    exit(2)
}

@MainActor final class FakeSpeech: LiveSpeechDriving {
    var log: [String] = []
    var receive: ((LiveSpeechEvent) -> Void)?
    func start(_ receive: @escaping (LiveSpeechEvent) -> Void) { log.append("start"); self.receive = receive }
    func finish() { log.append("finish") }
    func cancel() { log.append("cancel") }
}

final class FakeTransport: LiveAgentTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var fetches: [CheckedContinuation<[LiveAgentDestination], Error>] = []
    private var sends: [CheckedContinuation<LiveAgentDelivery, Never>] = []
    private var requests: [LiveAgentRequest] = []
    struct Failed: Error {}

    var sent: [LiveAgentRequest] { lock.withLock { requests } }
    var pendingFetches: Int { lock.withLock { fetches.count } }
    var pendingSends: Int { lock.withLock { sends.count } }

    func destinations() async throws -> [LiveAgentDestination] {
        try await withCheckedThrowingContinuation { c in lock.withLock { fetches.append(c) } }
    }
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {
        await withCheckedContinuation { c in lock.withLock { requests.append(request); sends.append(c) } }
    }
    func answerFetch(_ list: [LiveAgentDestination]?, index: Int = 0, line: Int = #line) {
        let c: CheckedContinuation<[LiveAgentDestination], Error>? =
            lock.withLock { index < fetches.count ? fetches.remove(at: index) : nil }
        guard let c else { bail("no pending fetch at \(index)", line: line) }
        if let list { c.resume(returning: list) } else { c.resume(throwing: Failed()) }
    }
    func answerSend(_ delivery: LiveAgentDelivery, line: Int = #line) {
        let c: CheckedContinuation<LiveAgentDelivery, Never>? =
            lock.withLock { sends.isEmpty ? nil : sends.removeFirst() }
        guard let c else { bail("no pending send", line: line) }
        c.resume(returning: delivery)
    }
}

// Not `pause`: an argument-less `await pause()` would pick Darwin's blocking pause(2).
func yieldAgentLoop(_ ms: Int = 40) async { try? await Task.sleep(for: .milliseconds(ms)) }
func waitArmed() async { await yieldAgentLoop(700) }
/// For a draft that must arm: the real timer's end, however busy the machine is (5 s at most).
@MainActor func waitArmed(_ session: LiveAgentSession) async {
    await waitArmed()
    for _ in 0..<500 where session.approvalID == nil { await yieldAgentLoop(10) }
}

let codex = LiveAgentDestination(pane: "%31", agentSessionID: "s1", kind: "codex",
                                 project: "/Users/example/haejo", session: "work", socket: "/tmp/tmux-501/default")
let claude = LiveAgentDestination(pane: "%7", agentSessionID: "s2", kind: "claude_code",
                                  project: "/Users/example/other", session: "main", socket: "/tmp/tmux-501/default")

nonisolated(unsafe) var unlocked = true  // main-actor fixture
let speech = FakeSpeech()
let transport = FakeTransport()
let session = LiveAgentSession(speech: speech, transport: transport, available: { unlocked })
var changes = 0
session.onChange = { changes += 1 }

@MainActor func start(_ draft: String = "", list: [LiveAgentDestination] = [codex, claude]) async {
    session.open(draft: draft)
    await yieldAgentLoop()
    transport.answerFetch(list)
    await yieldAgentLoop()
}

@MainActor func say(_ text: String) {
    session.pressBegan()
    speech.receive?(.listening)
    speech.receive?(.partial(String(text.prefix(2))))
    session.pressEnded()
    speech.receive?(.final(text))
}

@MainActor func ready(_ name: String, line: Int = #line) async -> UInt64? {
    let early = session.approvalID
    await waitArmed(session)
    check(early == nil, "\(name): not armed at once", line: line)
    return session.approvalID
}

@MainActor func rearms(_ name: String, line: Int = #line) async {
    let id = await ready(name, line: line)
    check(id != nil, "\(name): arms (\(session.status))", line: line)
}

@MainActor func blocked(_ name: String, line: Int = #line) async {
    check(session.approvalID == nil, "\(name): not armed at once", line: line)
    await waitArmed()
    check(session.approvalID == nil, "\(name): stays locked (\(session.status))", line: line)
}

// Independent rigs have their own process budget. Never shorten an approval
// delay or a negative observation to fit every scenario under one watchdog.
if CommandLine.arguments.dropFirst().first == "rigs" {
    await rigChecks()
    if failures == 0 { print("live-agent-rigs-pass"); exit(0) }
    print("failures: \(failures)")
    exit(1)
}
if CommandLine.arguments.dropFirst().first == "progressive" {
    await progressiveChecks()
    if failures == 0 { print("live-agent-progressive-pass"); exit(0) }
    print("failures: \(failures)")
    exit(1)
}

check(codex.displayName == "Codex · haejo · work · %31", "display name \(codex.displayName)")
check(claude.displayName == "Claude Code · other · main · %7", "display name \(claude.displayName)")
check(LiveAgentText.receipt("req-1") == "req-1" && LiveAgentText.receipt("") == ""
      && LiveAgentText.receipt("0123456789abcdef") == "01234567…"
      && LiveAgentText.receipt("a\u{202E}b c\n가") == "abc", "receipt is short and display-safe")

// 1. Spoken summary request: defaults, partial preview, review, one send.
await start()
check(session.destinations == [codex, claude] && session.selected == nil && !session.execute, "defaults")
check(session.status.contains("입력하거나 말해"), "empty status: \(session.status)")
session.pressBegan()
check(session.isRecording && speech.log == ["start"], "recording")
speech.receive?(.listening)
speech.receive?(.partial("이 페이지"))
check(session.partial == "이 페이지" && session.draft.isEmpty, "partial is preview only")
session.pressEnded()
check(speech.log.last == "finish" && session.isRecording, "finalizing")
speech.receive?(.final("이 페이지를 요약해 줘"))
check(!session.isRecording && session.draft == "이 페이지를 요약해 줘" && session.partial.isEmpty, "final draft")
await blocked("no target")
session.select(codex)
guard let first = await ready("summary") else { bail("summary never armed: \(session.status)") }
check(session.status.contains("질문으로 보낼 수 있어요") && !session.status.contains("검토"), "question wording: \(session.status)")
session.confirm(approvalID: first)
session.confirm(approvalID: first)
await yieldAgentLoop()
check(transport.sent.count == 1 && transport.pendingSends == 1, "double click sends once")
check(transport.sent.first == LiveAgentRequest(destination: codex, text: "이 페이지를 요약해 줘", execute: false,
                                                dispatchID: transport.sent.first?.dispatchID ?? UUID()), "request")
check(session.isSending && !session.canEdit && !session.canRecord && session.approvalID == nil, "sending locks")
transport.answerSend(.queued("req-1"))
await yieldAgentLoop()
check(!session.isSending && session.status.contains("전달했어요") && session.status.contains("접수 req-1")
      && session.status.contains("Tend"), "queued: \(session.status)")
check(!session.status.contains("완료"), "acceptance is not completion")
check(session.draft.isEmpty && session.selected == codex && !session.execute,
      "queued empties only the draft: \(session.draft.debugDescription)")
await blocked("nothing left to send after queued")
session.confirm(approvalID: first)
await yieldAgentLoop()
check(transport.sent.count == 1, "stale id after send")

// 2. Typed requests, explicit task opt-in; unknown and Live-known commands pass through untouched.
for (text, execute) in [("저장 버튼 눌러 줘", true), ("다운로드 폴더에서 가장 최근 파일 찾아 줘", false),
                        ("블라블라 쿼크 해 줘", false), ("3번째 줄 금액 15000원으로 바꿔 줘", true)] {
    session.edit("  " + text + "\n")
    session.setExecute(execute)
    guard let id = await ready(text) else { check(false, "armed \(text): \(session.status)"); continue }
    check(session.status.contains(execute ? "작업 실행으로" : "질문으로"), "mode wording \(session.status)")
    let before = transport.sent.count
    session.confirm(approvalID: id)
    await yieldAgentLoop()
    check(transport.sent.count == before + 1 && transport.sent.last?.text == text
          && transport.sent.last?.execute == execute, "typed \(text)")
    transport.answerSend(.queued("q"))
    await yieldAgentLoop()
}
check(transport.sent.count == 5, "five sends so far: \(transport.sent.count)")
check(Set(transport.sent.map(\.dispatchID)).count == transport.sent.count, "unique dispatch ids")

// 3. Changing target or mode invalidates the reviewed id.
session.edit("테스트를 돌려 줘")
let reviewed = await ready("target")
session.select(claude)
check(session.approvalID == nil, "target change disarms")
session.confirm(approvalID: reviewed ?? 0)
let retarget = await ready("retarget")
check(retarget != nil && retarget != reviewed, "new id after target change")
session.setExecute(!session.execute)
session.confirm(approvalID: retarget ?? 0)
session.edit("테스트를 돌려 줘!")
session.confirm(approvalID: retarget ?? 0)
await yieldAgentLoop()
check(transport.sent.count == 5, "stale ids never send")
session.select(nil)
await blocked("deselect")

// 4. Stop words cancel locally, never become a draft or a send, and never bring a review back.
session.select(codex)
let beforeStop = await ready("armed before a spoken stop")
check(beforeStop != nil, "armed before a spoken stop")
for word in ["취소", "중단", "멈춰", " 멈춰요. ", "취소해 줘"] {
    let before = session.draft
    say(word)
    check(session.draft == before && session.status.contains("취소했어요"), "spoken stop \(word): \(session.status)")
}
await blocked("spoken stop keeps the earlier review off")
session.confirm(approvalID: beforeStop ?? 0)
await yieldAgentLoop()
check(transport.sent.count == 5 && !session.isSending, "nothing sent after a spoken stop")
session.review()
await rearms("explicit review")
for word in ["취소", "중단", "멈춰", "그만", "stop"] {
    check(LiveAgentText.isStop(word) && LiveAgentText.check(word) == .failure(.stopWord), "stop word \(word)")
}
for text in ["멈추지 마", "취소 버튼 눌러 줘", "주문 취소해 줘", "멈춰?"] {
    check(!LiveAgentText.isStop(text), "not stop \(text)")
}
session.edit("멈춰")
await blocked("typed stop word")

// 5. Bounds: 2000 scalars allowed, more refused, never cut; blank and malformed refused.
let longest = String(repeating: "가", count: 2000)
session.edit(longest)
let allowed = await ready("2000")
check(allowed != nil, "2000 scalars allowed")
session.edit(longest + "나")
await blocked("2001")
check(session.draft.unicodeScalars.count == 2001, "2001 refused, not cut")
check(session.status.contains("2000자"), "too long notice")
for bad in ["   \n", "요약\u{202E}해 줘", "요약\u{0007}"] {
    session.edit(bad)
    await blocked("refused \(bad.debugDescription)")
}
session.edit(String(repeating: "가", count: 1999))
say("다")
check(session.draft.unicodeScalars.count == 1999 && session.status.contains("2000자"), "dictation over limit kept out")
await blocked("over-limit dictation keeps the review off")

// 6. Stale speech: editing or stopping cancels dictation; late events change nothing.
session.edit("원래 초안")
session.pressBegan()
let stale = speech.receive
session.edit("직접 고친 초안")
check(speech.log.last == "cancel" && !session.isRecording, "edit cancels dictation")
stale?(.final("늦게 온 말"))
check(session.draft == "직접 고친 초안", "stale final ignored")
session.pressBegan()
let stopped = speech.receive
session.stop()
stopped?(.final("멈춘 뒤 온 말"))
check(session.draft == "직접 고친 초안" && !session.isRecording && speech.log.last == "cancel", "stop cancels dictation")
session.pressBegan()
speech.receive?(.unavailable("microphone_denied"))
check(!session.isRecording && session.status.contains("직접 입력"), "speech failure notice")

// 6b. Partial or failed voice never re-arms an earlier review.
session.edit("부분 음성 시험")
await rearms("armed before partial voice")
session.pressBegan()
speech.receive?(.listening)
speech.receive?(.partial("부분"))
session.pressEnded()
speech.receive?(.unavailable("no_speech"))
check(session.draft == "부분 음성 시험" && session.status.contains("말소리를 듣지 못했어요"), "no speech: \(session.status)")
await blocked("failed voice keeps the review off")
session.review()
await rearms("review after failed voice")
session.pressBegan()
speech.receive?(.listening)
speech.receive?(.partial("반쯤"))
session.stop()
await blocked("stopped partial voice keeps the review off")
session.review()
await rearms("review after stopped voice")
say("요약\u{0007}")
check(session.draft == "부분 음성 시험" && session.status.contains("쓸 수 없어요"), "malformed voice kept out")
await blocked("malformed voice keeps the review off")
say("다시 해 줘")
check(session.draft == "부분 음성 시험 다시 해 줘", "good dictation appends")
await rearms("a successful dictation is a new draft to review")
check(transport.sent.count == 5, "voice never sends")

// 7. Lock: nothing records or sends; a lock mid-dictation cancels it.
session.edit("잠금 시험")
let lockedID = await ready("lock")
check(lockedID != nil, "armed before lock")
unlocked = false
check(session.approvalID == nil && !session.canRecord && !session.canEdit, "locked")
session.confirm(approvalID: lockedID ?? 0)
let starts = speech.log.count
session.pressBegan()
check(speech.log.count == starts, "no recording while locked")
unlocked = true
session.pressBegan()
unlocked = false
speech.receive?(.final("잠긴 뒤의 말"))
check(session.draft == "잠금 시험" && !session.isRecording && speech.log.last == "cancel", "lock cancels dictation")
unlocked = true
await yieldAgentLoop()
check(transport.sent.count == 5, "nothing sent while locked")

// 8. Outcomes: uncertain is explicit and locked; unavailable may be clicked again with a new id; changed refreshes.
session.edit("배포 상태 알려 줘")
if let id = await ready("uncertain") { session.confirm(approvalID: id) } else { check(false, "uncertain armed") }
await yieldAgentLoop(); transport.answerSend(.uncertain); await yieldAgentLoop()
check(session.status.contains("확인할 수 없어요") && session.status.contains("Tend"), "uncertain notice: \(session.status)")
await blocked("uncertain draft")
session.edit("배포 상태 알려 줘.")
if let id = await ready("unavailable") { session.confirm(approvalID: id) } else { check(false, "unavailable armed") }
await yieldAgentLoop(); transport.answerSend(.unavailable); await yieldAgentLoop()
check(session.status.contains("전달하지 못했어요"), "unavailable notice: \(session.status)")
if let id = await ready("retry") { session.confirm(approvalID: id) } else { check(false, "retry armed") }
await yieldAgentLoop()
check(transport.sent.count == 8 && transport.sent[6].dispatchID != transport.sent[7].dispatchID, "deliberate retry, new id")
transport.answerSend(.changed); await yieldAgentLoop()
check(session.selected == nil && transport.pendingFetches == 1 && session.status.contains("다시 골라"), "changed")
transport.answerFetch([claude]); await yieldAgentLoop()
check(session.destinations == [claude] && session.selected == nil, "refreshed list, no automatic pick")
await blocked("changed never forwards on its own")
check(transport.sent.count == 8, "no automatic resend after changed")

// 9. Refresh: a vanished target is dropped; a failed fetch drops the old list; success clears the error.
session.select(claude)
session.edit("목록 시험")
await rearms("armed before refresh")
session.refresh(); await yieldAgentLoop(); transport.answerFetch([codex]); await yieldAgentLoop()
check(session.selected == nil && session.status.contains("사라졌어요"), "vanished target: \(session.status)")
session.select(codex)
let beforeFail = await ready("before failed fetch")
check(beforeFail != nil, "armed before failed fetch")
session.refresh(); await yieldAgentLoop(); transport.answerFetch(nil); await yieldAgentLoop()
check(session.status.contains("불러오지 못했어요") && session.destinations.isEmpty && session.selected == nil,
      "failed fetch drops the old list and target: \(session.status)")
session.confirm(approvalID: beforeFail ?? 0); await yieldAgentLoop()
check(transport.sent.count == 8 && !session.isSending, "no send on a review from before a failed fetch")
await blocked("after failed fetch")
session.refresh()
check(!session.status.contains("불러오지 못했"), "stale error cleared while refreshing: \(session.status)")
await yieldAgentLoop(); transport.answerFetch([codex]); await yieldAgentLoop()
check(session.destinations == [codex] && session.selected == nil && !session.status.contains("불러오지 못했"),
      "successful refresh clears the stale error: \(session.status)")
session.refresh(); await yieldAgentLoop(); transport.answerFetch([]); await yieldAgentLoop()
check(session.destinations.isEmpty && session.status.contains("Tend에 연결된 에이전트가 없어요")
      && session.status.contains("다시 찾기"), "empty list hint: \(session.status)")
session.refresh(); await yieldAgentLoop(); transport.answerFetch([codex, codex]); await yieldAgentLoop()
check(session.destinations == [codex] && !session.status.contains("에이전트가 없어요"), "hint cleared, duplicates merged")
check(transport.sent.count == 8, "refresh never sends")

// 10. Stop or close during a send: explicit, late answers ignored, same content stays locked.
session.select(codex)
session.edit("로그를 정리해 줘")
if let id = await ready("stop send") { session.confirm(approvalID: id) } else { check(false, "stop send armed") }
await yieldAgentLoop()
check(transport.sent.count == 9, "handed off before stop")
session.stop()
check(!session.isSending && session.status.contains("이미 전달됐을 수 있으니"), "stop during send")
transport.answerSend(.queued("late")); await yieldAgentLoop()
check(!session.status.contains("전달했어요") && !session.status.contains("late"), "late answer ignored")
await blocked("interrupted draft")
session.review()
await blocked("handed-off content stays locked even after review")
session.edit("로그를 정리해 줘 지금")
if let id = await ready("close send") { session.confirm(approvalID: id) } else { check(false, "close send armed") }
await yieldAgentLoop()
check(transport.sent.count == 10, "handed off before close")
session.close()
check(session.status.contains("닫혀") && session.approvalID == nil && !session.canRecord, "closed")
transport.answerSend(.queued("late")); await yieldAgentLoop()
session.open(draft: "새 초안")
check(session.status.contains("이미 전달됐을 수 있으니") && session.selected == nil && !session.execute
      && session.draft == "새 초안", "carried notice, defaults on reopen")
await yieldAgentLoop(); transport.answerFetch([codex]); await yieldAgentLoop()

// 10b. Close or stop right after the click: the task checks before the transport, so nothing leaves.
session.select(codex)
session.edit("바로 닫을 요청")
if let id = await ready("close before hand-off") {
    session.confirm(approvalID: id)
    check(session.isSending, "sending after click")
    session.close()
} else { check(false, "close before hand-off armed") }
await yieldAgentLoop()
check(transport.sent.count == 10 && transport.pendingSends == 0, "close right after the click sends nothing")
session.open(draft: "바로 멈출 요청")
check(session.status.contains("아무것도 보내지 않았어요") && !session.status.contains("이미 전달됐을"),
      "carried not-sent notice: \(session.status)")
await yieldAgentLoop(); transport.answerFetch([codex]); await yieldAgentLoop()
session.select(codex)
if let id = await ready("stop before hand-off") {
    session.confirm(approvalID: id)
    session.stop()
} else { check(false, "stop before hand-off armed") }
check(!session.isSending && session.status.contains("아무것도 보내지 않았어요"), "stop before hand-off: \(session.status)")
await yieldAgentLoop()
check(transport.sent.count == 10 && transport.pendingSends == 0, "stop right after the click sends nothing")
await blocked("stopped before hand-off stays off")
session.review()
guard let again = await ready("explicit review after stop") else { bail("never re-armed: \(session.status)") }
session.confirm(approvalID: again); await yieldAgentLoop()
check(transport.sent.count == 11 && transport.sent.last?.text == "바로 멈출 요청", "explicit review sends once")
transport.answerSend(.queued("0123456789abcdef-long")); await yieldAgentLoop()
check(session.status.contains("접수 01234567…") && session.status.contains(codex.displayName), "short receipt: \(session.status)")
session.edit("다른 요청")
check(!session.status.contains("전달했어요"), "edit clears the delivered notice")

// 11. Stale fetch: an answer for a closed or superseded open is ignored.
session.close()
session.open(draft: "")
await yieldAgentLoop()
session.close()
session.open(draft: "")
await yieldAgentLoop()
check(transport.pendingFetches == 2, "two fetches pending: \(transport.pendingFetches)")
transport.answerFetch([claude], index: 0); await yieldAgentLoop()
check(session.destinations.isEmpty, "old fetch ignored")
transport.answerFetch([codex], index: 0); await yieldAgentLoop()
check(session.destinations == [codex], "current fetch used")
session.close()
await yieldAgentLoop()
check(transport.sent.count == 11 && transport.pendingSends == 0, "sends before 12: \(transport.sent.count)")

// 12. A second utterance is a fresh request: never the sent sentence plus the new words.
session.open(draft: "")
check(session.isLoading && session.destinations.isEmpty && session.status.contains("불러오고 있어요")
      && !session.status.contains("없어요"), "loading is not 'no agents': \(session.status)")
await yieldAgentLoop(); transport.answerFetch([codex, claude]); await yieldAgentLoop()
check(!session.isLoading, "loaded")
session.select(codex)
say("이 페이지를 요약해 줘")
if let id = await ready("first utterance") { session.confirm(approvalID: id) } else { check(false, "first utterance armed") }
await yieldAgentLoop(); transport.answerSend(.queued("r12")); await yieldAgentLoop()
check(session.draft.isEmpty && session.selected == codex && session.status.contains("전달했어요"),
      "delivered: draft emptied, target kept: \(session.status)")
say("다운로드 폴더에서 가장 최근 파일 찾아 줘")
check(session.draft == "다운로드 폴더에서 가장 최근 파일 찾아 줘", "second utterance alone: \(session.draft)")
guard let second = await ready("second utterance") else { bail("second utterance never armed: \(session.status)") }
check(session.status.contains("질문으로 보낼 수 있어요"), "second utterance ready: \(session.status)")
session.confirm(approvalID: second); await yieldAgentLoop()
check(transport.sent.count == 13 && transport.sent.last?.text == "다운로드 폴더에서 가장 최근 파일 찾아 줘",
      "second request is only the new words: \(transport.sent.last?.text ?? "")")
// Uncertain: the sentence stays on screen and locked; a spoken stop changes nothing.
transport.answerSend(.uncertain); await yieldAgentLoop()
check(session.draft == "다운로드 폴더에서 가장 최근 파일 찾아 줘" && session.status.contains("확인할 수 없어요"),
      "uncertain keeps the sentence: \(session.status)")
await blocked("uncertain sentence stays locked")
check(!session.canReview, "no review for a possibly delivered sentence")
say("취소")
check(session.status == "취소했어요. 아무것도 보내지 않았어요." && session.draft == "다운로드 폴더에서 가장 최근 파일 찾아 줘",
      "spoken stop after uncertain: \(session.status)")
check(!session.canReview, "still no review after a spoken stop on a locked sentence")
say("받은 파일 이름만 알려 줘")
check(session.draft == "받은 파일 이름만 알려 줘", "new words replace the possibly delivered sentence: \(session.draft)")
check(session.status.contains("전달됐을 수 있어요"), "uncertainty kept in view: \(session.status)")
await rearms("fresh sentence after uncertain")
session.edit("다운로드 폴더에서 가장 최근 파일 찾아 줘")
await blocked("the possibly delivered sentence stays locked")
// Interrupted after hand-off: same rule.
session.edit("받은 파일 이름만 알려 줘")
if let id = await ready("interrupt") { session.confirm(approvalID: id) } else { check(false, "interrupt armed") }
await yieldAgentLoop()
check(transport.sent.count == 14, "handed off before stop")
session.stop()
transport.answerSend(.queued("late")); await yieldAgentLoop()
check(session.draft == "받은 파일 이름만 알려 줘" && session.status.contains("이미 전달됐을 수 있으니"),
      "late queued after stop changes nothing: \(session.status)")
check(!session.canReview, "no review for an interrupted sentence")
say("최근 파일은 열지 말아 줘")
check(session.draft == "최근 파일은 열지 말아 줘", "new words after an interrupted send stand alone: \(session.draft)")
await rearms("fresh sentence after interruption")
// Held but nothing sent: review is offered, then used once, never re-armed by itself.
say("멈춰")
check(session.status == "취소했어요. 아무것도 보내지 않았어요." && session.canReview, "review offered for an unsent held draft")
await blocked("held draft stays off until review")
session.review()
check(!session.canReview, "review used")
await rearms("explicit review")
session.stop()
check(session.status == "멈췄어요." && session.canReview, "stop notice and review offered")
session.close()
await yieldAgentLoop()
check(transport.sent.count == 14 && transport.pendingSends == 0, "total sends \(transport.sent.count)")

// 13. Possibly delivered content keeps its caution through close and reopen until another request leaves.
@MainActor func reopenSame(_ text: String) async {
    session.close()
    await start(text)
    session.select(codex)
    session.setExecute(true)
}
let caution = "Tend에서 먼저 확인"
await start()
session.select(codex)
session.setExecute(true)
session.edit("서버를 재시작해 줘")
if let id = await ready("uncertain before close") { session.confirm(approvalID: id) } else { check(false, "armed") }
await yieldAgentLoop(); transport.answerSend(.uncertain); await yieldAgentLoop()
check(transport.sent.count == 15, "uncertain handed off")
await reopenSame("서버를 재시작해 줘")
await blocked("uncertain, closed and reopened: same target, mode and text")
check(session.status.contains(caution) && session.status.contains("다시 검토") && session.canReview,
      "uncertain caution after reopen: \(session.status)")
session.setExecute(false)
await rearms("another mode is not the same request")
check(!session.status.contains(caution), "no caution for another mode: \(session.status)")
session.setExecute(true)
await blocked("back to the same mode")
session.select(claude)
await rearms("another agent is not the same request")
session.select(codex)
await blocked("back to the same agent")
session.review()
check(!session.canReview, "acknowledged")
guard let acknowledgedID = await ready("acknowledged after reopen") else { bail("never armed: \(session.status)") }
check(session.status.contains("보낼 수 있어요") && session.status.contains(caution),
      "caution stays with the acknowledged draft: \(session.status)")
session.edit("서버를 재시작해 줘 ")
await blocked("whitespace-only change is the same request and needs a new acknowledgment")
check(session.status.contains(caution), "caution after an edit: \(session.status)")
session.close()
await reopenSame("서버를 재시작해 줘")
await blocked("acknowledgment is not kept across close")
check(transport.sent.count == 15, "nothing re-sent silently")
// The acknowledged resend leaves, then a close interrupts it after hand-off: same caution again.
session.review()
guard let resend = await ready("acknowledged resend") else { bail("never armed: \(session.status)") }
check(resend != acknowledgedID, "new id")
session.confirm(approvalID: resend); await yieldAgentLoop()
check(transport.sent.count == 16 && transport.sent.last?.execute == true, "deliberate resend")
session.close()
transport.answerSend(.queued("late")); await yieldAgentLoop()
session.open(draft: "서버를 재시작해 줘")
check(session.status.contains("이미 전달됐을 수 있으니"), "carried interrupted notice: \(session.status)")
await yieldAgentLoop(); transport.answerFetch([codex, claude]); await yieldAgentLoop()
session.select(codex)
session.setExecute(true)
await blocked("interrupted by close, reopened")
check(session.status.contains(caution) && session.canReview, "interrupted caution after reopen: \(session.status)")
// Stopped after hand-off, then closed and reopened: same caution.
session.review()
if let id = await ready("resend before stop") { session.confirm(approvalID: id) } else { check(false, "armed") }
await yieldAgentLoop()
check(transport.sent.count == 17, "handed off before stop")
session.stop()
transport.answerSend(.queued("late")); await yieldAgentLoop()
await reopenSame("서버를 재시작해 줘")
await blocked("interrupted by stop, closed and reopened")
check(session.status.contains(caution), "stopped caution after reopen: \(session.status)")
// A queued delivery leaves no caution; it replaces the earlier marker.
session.review()
if let id = await ready("queued resend") { session.confirm(approvalID: id) } else { check(false, "armed") }
await yieldAgentLoop(); transport.answerSend(.queued("ok")); await yieldAgentLoop()
check(transport.sent.count == 18, "queued resend")
await reopenSame("서버를 재시작해 줘")
await rearms("queued leaves no cross-open caution")
check(!session.status.contains(caution) && !session.canReview, "no caution after queued: \(session.status)")
// A close before hand-off sends nothing and leaves no caution.
if let id = session.approvalID {
    session.confirm(approvalID: id)
    session.close()
} else { check(false, "armed") }
await yieldAgentLoop()
check(transport.sent.count == 18 && transport.pendingSends == 0, "close before hand-off sends nothing")
await start("서버를 재시작해 줘")
check(session.status.contains("아무것도 보내지 않았어요"), "not-sent notice: \(session.status)")
session.select(codex)
session.setExecute(true)
await rearms("pre-hand-off close leaves no caution")
check(!session.status.contains(caution), "no caution after pre-hand-off close: \(session.status)")
session.close()
await yieldAgentLoop()
check(transport.sent.count == 18 && transport.pendingSends == 0, "total sends \(transport.sent.count)")
check(changes > 0, "onChange fired")

if failures == 0 { print("live-agent-session-pass") } else { print("failures: \(failures)"); exit(1) }

// 14. Remembered destination: only the last agent picked by hand and queued, only on this
// open's first fresh roster, only when it is there unchanged in every field and unambiguous.
// Each rig is its own session object (its own launch-scoped memory) with its own transport.
@MainActor final class Rig {
    let speech: FakeSpeech
    let transport: FakeTransport
    let session: LiveAgentSession
    init() {
        speech = FakeSpeech()
        transport = FakeTransport()
        session = LiveAgentSession(speech: speech, transport: transport, available: { unlocked })
    }

    /// Close, open with `draft`, answer this open's first fetch with `list` (nil: it fails).
    func reopen(_ draft: String = "", _ list: [LiveAgentDestination]?, line: Int = #line) async {
        session.close()
        session.open(draft: draft)
        check(session.selected == nil && !session.isPreselected, "nothing chosen before the roster", line: line)
        await yieldAgentLoop()
        transport.answerFetch(list, line: line)
        await yieldAgentLoop()
    }

    func remembers(_ expected: LiveAgentDestination?, _ list: [LiveAgentDestination], _ name: String,
                   line: Int = #line) async {
        await reopen("", list, line: line)
        check(session.selected == expected && session.isPreselected == (expected != nil),
              "\(name): \(session.selected?.displayName ?? "none")", line: line)
    }

    /// Edit, wait for arming, click once; answer with `delivery` unless nil (left in flight).
    func send(_ text: String, _ delivery: LiveAgentDelivery?, line: Int = #line) async {
        session.edit(text)
        await waitArmed(session)
        guard let id = session.approvalID else { return check(false, "armed \(text): \(session.status)", line: line) }
        session.confirm(approvalID: id)
        await yieldAgentLoop()
        if let delivery { transport.answerSend(delivery, line: line); await yieldAgentLoop() }
    }

    /// Picks codex by hand and has Tend queue one request for it.
    func learnCodex(line: Int = #line) async {
        await reopen("", [codex, claude], line: line)
        session.select(codex)
        await send("처음 요청", .queued("r"), line: line)
        check(session.status.contains("전달했어요"), "learned: \(session.status)", line: line)
    }
}
@MainActor func rigChecks() async {
let hint = LiveAgentSession.preselectedHint

// 14a. First use never infers, not even a sole agent.
do {
    let rig = Rig()
    await rig.reopen("요약해 줘", [codex])
    check(rig.session.selected == nil && !rig.session.isPreselected, "first use: sole agent not chosen")
    check(rig.session.status.contains("골라 주세요") && !rig.session.status.contains(hint), "first use: \(rig.session.status)")
    await waitArmed()
    check(rig.session.approvalID == nil && rig.transport.sent.isEmpty, "first use: nothing armed or sent")
    // An agent picked but never queued is not remembered either.
    rig.session.select(codex)
    await rig.remembers(nil, [codex], "picked but nothing sent")
    rig.session.select(codex)
    await rig.send("실패할 요청", .unavailable)
    await rig.remembers(nil, [codex], "picked, send unavailable")
    check(Rig().session.selected == nil, "a new session object starts empty")
}

// 14b. Reopen: preselected and shown, never sent, question mode, armed only after armDelay.
do {
    let rig = Rig()
    await rig.learnCodex()
    rig.session.close()
    rig.session.open(draft: "이 페이지를 요약해 줘")
    await yieldAgentLoop()
    check(rig.session.selected == nil, "not before the fresh roster")
    rig.transport.answerFetch([claude, codex]); await yieldAgentLoop()
    check(rig.session.selected == codex && rig.session.isPreselected && !rig.session.execute, "preselected, question")
    check(rig.session.approvalID == nil, "preselection is not an approval")
    check(rig.session.status.contains(hint), "hint while not armed: \(rig.session.status)")
    await waitArmed(rig.session)
    check(rig.session.approvalID != nil && rig.session.status.contains("질문으로 보낼 수 있어요")
          && rig.session.status.contains(hint), "armed after armDelay with the hint: \(rig.session.status)")
    await yieldAgentLoop(200)
    check(rig.transport.sent.count == 1 && rig.transport.pendingSends == 0, "never sent on its own")
    if let id = rig.session.approvalID { rig.session.confirm(approvalID: id) }
    await yieldAgentLoop()
    check(rig.transport.sent.count == 2 && rig.transport.sent.last?.destination == codex
          && rig.transport.sent.last?.execute == false, "one deliberate click sends one question")
    rig.transport.answerSend(.queued("r2")); await yieldAgentLoop()
    await rig.remembers(codex, [codex, claude], "a send to the preselected agent keeps the memory")
    check(rig.session.status == "보낼 내용을 입력하거나 말해 주세요. " + hint, "empty draft hint: \(rig.session.status)")
    rig.session.setExecute(true)
    check(rig.session.isPreselected && rig.session.status.contains(hint), "mode change is not a pick")
    await rig.remembers(codex, [codex, claude], "mode is not remembered")
    check(!rig.session.execute, "mode back to question on reopen")
}

// 14c. A pick by hand (an agent or none) while open is never overridden by a refresh.
do {
    let rig = Rig()
    await rig.learnCodex()
    await rig.remembers(codex, [codex, claude], "remembered")
    rig.session.select(claude)
    check(rig.session.selected == claude && !rig.session.isPreselected && !rig.session.status.contains(hint),
          "manual choice: \(rig.session.status)")
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == claude, "refresh keeps the manual choice")
    rig.session.select(nil)
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPreselected, "refresh keeps choosing none")
    await waitArmed()
    check(rig.transport.sent.count == 1, "nothing sent")
    await rig.remembers(codex, [codex, claude], "claude was never queued: still codex")
    rig.session.select(nil)
    check(rig.session.selected == nil && !rig.session.isPreselected, "explicit deselect of the preselected agent")
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil, "refresh after deselect")
    await rig.remembers(nil, [codex, claude], "deselecting the preselected agent forgets it")
}

// 14d. Only a queued answer for a hand-picked agent updates the memory; nothing else does.
do {
    let rig = Rig()
    await rig.learnCodex()
    await rig.reopen("", [codex, claude])
    rig.session.select(claude)
    await rig.send("불확실한 요청", .uncertain)
    await rig.remembers(codex, [codex, claude], "uncertain does not update")
    rig.session.select(claude)
    await rig.send("못 보낸 요청", .unavailable)
    await rig.remembers(codex, [codex, claude], "unavailable does not update")
    rig.session.select(claude)
    await rig.send("멈출 요청", nil)
    rig.session.stop()
    rig.transport.answerSend(.queued("late")); await yieldAgentLoop()
    await rig.remembers(codex, [codex, claude], "stopped after hand-off, late queued, does not update")
    rig.session.select(claude)
    await rig.send("닫을 요청", nil)
    rig.session.close()
    rig.transport.answerSend(.queued("late")); await yieldAgentLoop()
    await rig.remembers(codex, [codex, claude], "closed after hand-off, late queued, does not update")
    rig.session.select(claude)
    rig.session.edit("바로 멈출 요청")
    await waitArmed(rig.session)
    let sentBefore = rig.transport.sent.count
    if let id = rig.session.approvalID { rig.session.confirm(approvalID: id); rig.session.stop() }
    else { check(false, "armed before an immediate stop") }
    await yieldAgentLoop()
    check(rig.transport.sent.count == sentBefore, "stopped before hand-off sends nothing")
    await rig.remembers(codex, [codex, claude], "stopped before hand-off does not update")
    // The remembered agent changed under a send: forgotten, and the refresh after it never picks.
    await rig.send("상태가 바뀔 요청", .changed)
    check(rig.session.selected == nil && rig.transport.pendingFetches == 1, "changed drops the target")
    rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPreselected, "no pick after changed")
    await rig.remembers(nil, [codex, claude], "changed forgets")
    check(rig.transport.sent.allSatisfy { $0.destination == claude || $0.text == "처음 요청"
                                          || $0.text == "상태가 바뀔 요청" }, "only deliberate sends")
    // A later queued request to a hand-picked agent becomes the memory.
    rig.session.select(claude)
    await rig.send("새로 고른 곳", .queued("r3"))
    await rig.remembers(claude, [codex, claude], "queued to a hand-picked agent updates")
}

// 14e. Identity is every field; a lookalike (same name, same pane, same session id) never matches.
let lookalikes = [
    LiveAgentDestination(pane: "%32", agentSessionID: "s1", kind: "codex", project: "/Users/example/haejo",
                         session: "work", socket: "/tmp/tmux-501/default"),
    LiveAgentDestination(pane: "%31", agentSessionID: "s9", kind: "codex", project: "/Users/example/haejo",
                         session: "work", socket: "/tmp/tmux-501/default"),
    LiveAgentDestination(pane: "%31", agentSessionID: "s1", kind: "claude_code", project: "/Users/example/haejo",
                         session: "work", socket: "/tmp/tmux-501/default"),
    LiveAgentDestination(pane: "%31", agentSessionID: "s1", kind: "codex", project: "/Users/elsewhere/haejo",
                         session: "work", socket: "/tmp/tmux-501/default"),
    LiveAgentDestination(pane: "%31", agentSessionID: "s1", kind: "codex", project: "/Users/example/haejo",
                         session: "work2", socket: "/tmp/tmux-501/default"),
    LiveAgentDestination(pane: "%31", agentSessionID: "s1", kind: "codex", project: "/Users/example/haejo",
                         session: "work", socket: "/tmp/tmux-501/other"),
]
for (index, other) in lookalikes.enumerated() {
    let rig = Rig()
    await rig.learnCodex()
    await rig.remembers(nil, [other, claude], "lookalike \(index) is not preselected")
    await rig.remembers(nil, [codex, claude], "lookalike \(index): memory is gone, no later loose match")
}
check(lookalikes[3].displayName == codex.displayName && lookalikes[5].displayName == codex.displayName,
      "same display name is not the same agent")

// 14f. Unique: exact duplicates merge; another entry with its session id or pane is ambiguous.
do {
    let rig = Rig()
    await rig.learnCodex()
    await rig.remembers(codex, [codex, claude, codex], "exact duplicates merge")
    await rig.remembers(nil, [codex, lookalikes[0], claude], "another pane with the same agent session id")
    await rig.remembers(nil, [codex, claude], "ambiguity forgets")
    let other = Rig()
    await other.learnCodex()
    await other.remembers(nil, [codex, lookalikes[1]], "another agent in the same pane")
}

// 14g. Fresh roster only: a failed first fetch or a later refresh never preselects; absence forgets.
do {
    let rig = Rig()
    await rig.learnCodex()
    await rig.reopen("", nil)
    check(rig.session.selected == nil && rig.session.status.contains("불러오지 못했어요"), "failed first fetch")
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPreselected, "a later refresh never preselects")
    await rig.remembers(codex, [codex, claude], "a failed fetch keeps the memory")
    // Locked when the roster arrives: nothing chosen.
    rig.session.close()
    rig.session.open(draft: "")
    await yieldAgentLoop()
    unlocked = false
    rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPreselected, "no preselection while locked")
    unlocked = true
    await rig.remembers(codex, [codex, claude], "after the lock")
    await rig.remembers(nil, [claude], "absent from a fresh roster")
    await rig.remembers(nil, [codex, claude], "absence forgets")
}

// 14h. Latches survive a preselection: a held draft still needs review, a possibly delivered one its caution.
do {
    let rig = Rig()
    await rig.learnCodex()
    rig.session.close()
    rig.session.open(draft: "보류된 초안")
    await yieldAgentLoop()
    rig.session.pressBegan()
    rig.speech.receive?(.unavailable("no_speech"))
    rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == codex && rig.session.isPreselected, "preselected under a held draft")
    await waitArmed()
    check(rig.session.approvalID == nil && rig.session.canReview, "held draft still needs review")
    rig.session.review()
    await waitArmed(rig.session)
    check(rig.session.approvalID != nil && rig.session.isPreselected, "armed only after review")
    await rig.send("서버를 재시작해 줘", .uncertain)
    check(rig.transport.sent.last?.destination == codex, "sent to the preselected agent on a click")
    await rig.reopen("서버를 재시작해 줘", [codex, claude])
    check(rig.session.selected == codex, "uncertain to the preselected agent keeps the same memory")
    await waitArmed()
    check(rig.session.approvalID == nil && rig.session.canReview
          && rig.session.status.contains("Tend에서 먼저 확인") && rig.session.status.contains(hint),
          "possibly delivered caution is kept: \(rig.session.status)")
    rig.session.close()
    await yieldAgentLoop()
    check(rig.transport.pendingSends == 0 && rig.transport.sent.count == 2, "rig sends \(rig.transport.sent.count)")
}

// 15. Explicit pin: picked from this open's fresh roster only, exact and unique, never over a
// manual choice, never again once dropped, never sent on its own; it replaces the .11 memory.
let pinHint = LiveAgentSession.pinnedHint
do {
    // 15a. Even on first use, the pin is shown picked; approval still needs armDelay; nothing sent.
    let rig = Rig()
    rig.session.pinnedMatch = { $0 == codex }
    await rig.reopen("요약해 줘", [claude, codex])
    check(rig.session.selected == codex && rig.session.isPinned && !rig.session.isPreselected, "pinned pick")
    check(!rig.session.execute && rig.session.approvalID == nil, "pin is not an approval and keeps question mode")
    check(rig.session.status.contains(pinHint) && !rig.session.status.contains(hint), "pin hint: \(rig.session.status)")
    await waitArmed(rig.session)
    check(rig.session.approvalID != nil && rig.session.status.contains(pinHint), "armed after armDelay: \(rig.session.status)")
    await yieldAgentLoop(200)
    check(rig.transport.sent.isEmpty && rig.transport.pendingSends == 0, "pin never sends")
    // A send to the pinned agent is not a pick by hand: no .11 memory from it.
    await rig.send("핀으로 보낼 요청", .queued("p1"))
    check(rig.transport.sent.count == 1 && rig.transport.sent.last?.destination == codex, "one click, one send")
    rig.session.pinnedMatch = nil
    await rig.remembers(nil, [codex, claude], "a send to the pinned agent leaves no memory")

    // 15b. The pin wins over the memory; a missing pin suppresses the memory without forgetting it.
    rig.session.select(claude)
    await rig.send("손으로 고른 곳", .queued("p2"))
    rig.session.pinnedMatch = { $0 == codex }
    await rig.reopen("", [claude, codex])
    check(rig.session.selected == codex && rig.session.isPinned && !rig.session.isPreselected, "pin over memory")
    await rig.reopen("", [claude])
    check(rig.session.selected == nil && !rig.session.isPreselected && !rig.session.isPinned
          && rig.session.status == LiveAgentSession.pinMissing, "missing pin: no fallback: \(rig.session.status)")
    rig.session.pinnedMatch = nil
    await rig.remembers(claude, [claude, codex], "memory kept while the pin was set")
    rig.session.pinnedMatch = { $0 == codex }

    // 15c. Manual choices win: a refresh never re-picks the pin; choosing none keeps the memory.
    await rig.reopen("", [codex, claude])
    rig.session.select(claude)
    check(rig.session.selected == claude && !rig.session.isPinned && !rig.session.status.contains(pinHint), "manual over pin")
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == claude, "refresh keeps the manual choice over the pin")
    await rig.reopen("", [codex, claude])
    rig.session.select(nil)
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPinned, "choosing none over the pin holds")
    rig.session.pinnedMatch = nil
    await rig.remembers(claude, [codex, claude], "deselecting the pin is not forgetting the memory")
    rig.session.pinnedMatch = { $0 == codex }

    // 15d. Exact and unique only: two hits, or a rival with the same session id or pane, pick nothing.
    rig.session.pinnedMatch = { $0.agentSessionID == "s1" }
    await rig.reopen("", [codex, lookalikes[0], claude])
    check(rig.session.selected == nil && !rig.session.isPinned, "two pin hits: nothing picked")
    rig.session.pinnedMatch = { $0 == codex }
    await rig.reopen("", [codex, lookalikes[1], claude])
    check(rig.session.selected == nil && !rig.session.isPinned, "a rival in the same pane: nothing picked")
    await rig.reopen("", [lookalikes[3], claude])
    check(rig.session.selected == nil, "a lookalike is not the pin")

    // 15e. A later refresh, a failed first fetch or a lock never pick the pin.
    await rig.reopen("", nil)
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPinned, "no pin from a later refresh")
    rig.session.close(); rig.session.open(draft: ""); await yieldAgentLoop()
    unlocked = false
    rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPinned, "no pin while locked")
    unlocked = true
    check(rig.session.status != LiveAgentSession.pinMissing, "a pin present but locked out is not called missing")

    // 15f. Changed under a send to the pin: dropped and not picked again in this open.
    await rig.reopen("", [codex, claude])
    let before = rig.transport.sent.count
    await rig.send("바뀔 요청", .changed)
    check(rig.session.selected == nil && !rig.session.isPinned && rig.transport.pendingFetches == 1, "changed drops the pin")
    rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPinned, "no re-pick after changed")
    await waitArmed()
    check(rig.transport.sent.count == before + 1, "no resend after changed")

    // 15g. Latches survive a pinned pick: a held draft still needs review; the mode is untouched.
    rig.session.close(); rig.session.open(draft: "보류된 초안"); await yieldAgentLoop()
    rig.session.pressBegan()
    rig.speech.receive?(.unavailable("no_speech"))
    rig.transport.answerFetch([codex, claude]); await yieldAgentLoop()
    check(rig.session.selected == codex && rig.session.isPinned && rig.session.draft == "보류된 초안", "pinned under a held draft")
    await waitArmed()
    check(rig.session.approvalID == nil && rig.session.canReview, "held draft still needs review under the pin")
    // A complete roster where the pin turned ambiguous drops it; nothing re-picks it.
    rig.session.refresh(); await yieldAgentLoop(); rig.transport.answerFetch([codex, lookalikes[0]]); await yieldAgentLoop()
    check(rig.session.selected == nil && !rig.session.isPinned && rig.session.status.contains("사라졌어요"),
          "ambiguous pin dropped: \(rig.session.status)")
    rig.session.close()
    await yieldAgentLoop()
    check(rig.transport.pendingSends == 0, "no pending sends")
}

// 16. Speech callbacks: accepted for every successful dictation, fresh only for one pressed on an
// empty draft and released on purpose. Both only report; nothing is sent or armed by them.
do {
    let rig = Rig()
    var heard: [String] = []
    rig.session.onAcceptedSpeech = { heard.append("accepted:" + $0) }
    rig.session.onFreshSpeech = { heard.append("fresh:" + $0) }
    @MainActor func speak(_ text: String, release: Bool = true) {
        rig.session.pressBegan()
        rig.speech.receive?(.listening)
        if release { rig.session.pressEnded() }
        rig.speech.receive?(.final(text))
    }
    await rig.reopen("", [codex, claude])
    rig.session.select(codex)
    speak("이 페이지를 요약해 줘")
    check(heard == ["accepted:이 페이지를 요약해 줘", "fresh:이 페이지를 요약해 줘"], "fresh standalone speech: \(heard)")
    check(rig.session.approvalID == nil && rig.transport.sent.isEmpty, "callbacks neither arm nor send")
    heard = []
    speak("그리고 표로")
    check(heard == ["accepted:이 페이지를 요약해 줘 그리고 표로"], "joined speech is accepted, not fresh: \(heard)")
    heard = []
    rig.session.edit("")
    speak("놓기 전에 끝난 말", release: false)
    check(rig.session.draft == "놓기 전에 끝난 말" && heard == ["accepted:놓기 전에 끝난 말"],
          "early final before release is never fresh: \(heard)")
    heard = []
    rig.session.edit("")
    for word in ["취소", "요약\u{0007}", "   "] { speak(word) }
    rig.session.pressBegan(); rig.speech.receive?(.listening); rig.session.pressEnded()
    rig.speech.receive?(.unavailable("no_speech"))
    rig.session.pressBegan(); rig.speech.receive?(.listening); rig.session.pressEnded()
    let stale = rig.speech.receive
    rig.session.stop()
    stale?(.final("멈춘 뒤 온 말"))
    rig.session.pressBegan(); rig.speech.receive?(.listening); rig.session.pressEnded()
    unlocked = false
    rig.speech.receive?(.final("잠긴 뒤의 말"))
    unlocked = true
    rig.session.pressBegan(); rig.speech.receive?(.listening)
    rig.session.edit("직접 고침")
    rig.session.pressEnded()
    let cancelled = rig.speech.receive
    cancelled?(.final("취소된 말"))
    check(heard.isEmpty && rig.session.draft == "직접 고침", "stop word, malformed, blank, failed, stale, locked: \(heard)")
    // Over the limit is not accepted.
    rig.session.edit(String(repeating: "가", count: 1999))
    speak("다다")
    check(heard.isEmpty, "over-limit dictation is not accepted")
    // Re-entrancy: an accepted callback that edits ends the chain; one that closes stops everything.
    rig.session.edit("")
    rig.session.onAcceptedSpeech = { text in heard.append("accepted:" + text); rig.session.edit(text + "?") }
    speak("고쳐질 말")
    check(heard == ["accepted:고쳐질 말"] && rig.session.draft == "고쳐질 말?", "edit in accepted ends the chain: \(heard)")
    heard = []
    rig.session.edit("")
    rig.session.onAcceptedSpeech = { text in heard.append("accepted:" + text); rig.session.close() }
    speak("닫힐 말")
    check(heard == ["accepted:닫힐 말"], "close in accepted ends the chain: \(heard)")
    rig.session.onAcceptedSpeech = { heard.append("accepted:" + $0) }
    heard = []
    // After a queued send the draft is empty: the next words are fresh again; a reply to an
    // uncertain send replaces the sentence but was not pressed on an empty draft, so it is not fresh.
    await rig.reopen("", [codex, claude])
    rig.session.select(codex)
    await rig.send("첫 요청", .queued("r"))
    heard = []
    speak("다음 요청")
    check(heard == ["accepted:다음 요청", "fresh:다음 요청"], "fresh after a queued send: \(heard)")
    await rig.send("다음 요청", .uncertain)
    heard = []
    speak("새 문장")
    check(rig.session.draft == "새 문장" && heard == ["accepted:새 문장"], "replacing a possibly delivered sentence: \(heard)")
    let sends = rig.transport.sent.count
    await waitArmed()
    check(rig.transport.sent.count == sends && rig.transport.pendingSends == 0, "speech callbacks never send")
    rig.session.close()
}

}

// MARK: - Progressive listing (run with the `progressive` argument)

/// A progressive transport driven by hand: each scan waits until the test pushes snapshots
/// and finishes it, so slow, late, stale and duplicate answers need no wall-clock timing.
final class ScanTransport: LiveAgentProgressiveTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var updates: [@Sendable (LiveAgentScan) async -> Void] = []
    private var finishes: [CheckedContinuation<LiveAgentScan, Error>?] = []
    private var requests: [LiveAgentRequest] = []
    private var sends: [CheckedContinuation<LiveAgentDelivery, Never>] = []
    private var plain = 0
    struct Failed: Error {}

    var scans: Int { lock.withLock { updates.count } }
    var plainCalls: Int { lock.withLock { plain } }
    var sent: [LiveAgentRequest] { lock.withLock { requests } }

    func destinations() async throws -> [LiveAgentDestination] {
        lock.withLock { plain += 1 }
        throw Failed()
    }
    func scan(_ update: @escaping @Sendable (LiveAgentScan) async -> Void) async throws -> LiveAgentScan {
        try await withCheckedThrowingContinuation { c in lock.withLock { updates.append(update); finishes.append(c) } }
    }
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {
        await withCheckedContinuation { c in lock.withLock { requests.append(request); sends.append(c) } }
    }
    /// A still-running snapshot for scan `index` (default: the latest).
    func push(_ list: [LiveAgentDestination], scan index: Int? = nil, line: Int = #line) async {
        let update: (@Sendable (LiveAgentScan) async -> Void)? = lock.withLock {
            let i = index ?? updates.count - 1
            return i >= 0 && i < updates.count ? updates[i] : nil
        }
        guard let update else { bail("no scan to push to", line: line) }
        await update(LiveAgentScan(destinations: list, progress: .scanning))
    }
    /// Ends scan `index` (default: the latest) with `list`, or fails it when nil.
    func finish(_ list: [LiveAgentDestination]?, _ progress: LiveAgentScan.Progress = .complete, scan index: Int? = nil,
                line: Int = #line) {
        let c: CheckedContinuation<LiveAgentScan, Error>? = lock.withLock {
            let i = index ?? finishes.count - 1
            guard i >= 0, i < finishes.count, let c = finishes[i] else { return nil }
            finishes[i] = nil
            return c
        }
        guard let c else { bail("no scan to finish", line: line) }
        if let list { c.resume(returning: LiveAgentScan(destinations: list, progress: progress)) } else { c.resume(throwing: Failed()) }
    }
    func answerSend(_ delivery: LiveAgentDelivery, line: Int = #line) {
        let c: CheckedContinuation<LiveAgentDelivery, Never>? = lock.withLock { sends.isEmpty ? nil : sends.removeFirst() }
        guard let c else { bail("no pending send", line: line) }
        c.resume(returning: delivery)
    }
}

@MainActor func progressiveChecks() async {
    let scan = ScanTransport()
    let s = LiveAgentSession(speech: FakeSpeech(), transport: scan, available: { unlocked })
    let more = LiveAgentSession.stillScanning, partialList = LiveAgentSession.partialList

    // P1. Usable before the listing ends: pick, review and send while it keeps going.
    s.open(draft: "")
    await yieldAgentLoop()
    check(scan.scans == 1 && scan.plainCalls == 0, "the progressive scan is used, not the whole-list call")
    check(s.isLoading && s.destinations.isEmpty && s.status.contains("불러오고 있어요"), "loading: \(s.status)")
    await scan.push([codex])
    check(s.destinations == [codex] && s.isLoading && s.canEdit && s.canRefresh, "first agent usable at once")
    check(s.selected == nil && !s.isPreselected && s.status.contains(more), "no automatic pick; still scanning said: \(s.status)")
    s.select(codex)
    s.edit("테스트 돌려 줘")
    await waitArmed(s)
    guard let id = s.approvalID else { bail("never armed while scanning: \(s.status)") }
    check(s.status.contains("보낼 수 있어요") && s.status.contains(more), "ready while scanning: \(s.status)")
    await scan.push([codex, claude])
    check(s.destinations == [codex, claude] && s.selected == codex && s.approvalID == id && s.draft == "테스트 돌려 줘",
          "a late agent keeps the pick, the approval and the draft")
    s.confirm(approvalID: id)
    await yieldAgentLoop()
    check(scan.sent.count == 1 && scan.sent.first?.destination == codex, "one deliberate send while scanning")
    scan.answerSend(.queued("r1")); await yieldAgentLoop()
    scan.finish([codex, claude]); await yieldAgentLoop()
    check(!s.isLoading && s.destinations == [codex, claude] && s.selected == codex, "complete roster")

    // P2. Memory: never from a snapshot or a partial roster, which also never forget it.
    s.close(); s.open(draft: ""); await yieldAgentLoop()
    await scan.push([codex, claude])
    check(s.selected == nil && !s.isPreselected, "no preselection from a running listing")
    scan.finish([codex, claude], .partial); await yieldAgentLoop()
    check(s.selected == nil && !s.isPreselected && s.status.contains(partialList), "nor from a partial one: \(s.status)")
    s.close(); s.open(draft: ""); await yieldAgentLoop()
    await scan.push([claude])
    check(s.selected == nil, "not before the roster is complete")
    scan.finish([claude, codex]); await yieldAgentLoop()
    check(s.selected == codex && s.isPreselected && s.approvalID == nil, "complete roster preselects, nothing armed")
    check(scan.sent.count == 1, "preselection never sends")

    // P3. A refresh re-confirms the pick before approval; a later duplicate drops it and its approval.
    s.refresh(); await yieldAgentLoop()
    check(s.approvalID == nil && s.isLoading, "refreshing: no approval")
    await scan.push([claude])
    check(s.destinations == [claude] && s.selected == codex && s.approvalID == nil
          && s.status.contains(LiveAgentSession.rechecking), "pick waits for re-confirmation: \(s.status)")
    await scan.push([claude, codex])
    s.edit("두 번째 요청")
    await waitArmed(s)
    guard let second = s.approvalID else { bail("never re-armed: \(s.status)") }
    await scan.push([claude])
    check(s.selected == nil && !s.isPreselected && s.approvalID == nil && s.status.contains("사라졌어요"),
          "ambiguity found later drops the pick: \(s.status)")
    s.confirm(approvalID: second); await yieldAgentLoop()
    check(scan.sent.count == 1 && s.draft == "두 번째 요청", "no send after the loss; draft kept")
    scan.finish([claude], .partial); await yieldAgentLoop()

    // P4. Stale work: a replaced scan, a stopped scan and a closed open change nothing.
    s.refresh(); await yieldAgentLoop()
    await scan.push([codex])
    let replaced = scan.scans - 1
    s.refresh(); await yieldAgentLoop()
    await scan.push([codex, claude], scan: replaced)
    scan.finish([claude], scan: replaced); await yieldAgentLoop()
    check(s.destinations == [codex] && s.isLoading, "a replaced scan is ignored: \(s.destinations.map(\.pane))")
    await scan.push([claude])
    let stopped = scan.scans - 1
    s.stop()
    check(!s.isLoading && s.destinations == [claude] && s.status == "멈췄어요." && s.draft == "두 번째 요청",
          "stop keeps what was confirmed: \(s.status)")
    s.select(claude)
    check(s.status.contains(partialList), "a stopped listing is said to be partial: \(s.status)")
    await scan.push([codex, claude], scan: stopped)
    scan.finish([codex, claude], scan: stopped); await yieldAgentLoop()
    check(s.destinations == [claude] && s.selected == claude, "late answers after stop ignored")
    s.close(); s.open(draft: "새 초안"); await yieldAgentLoop()
    await scan.push([codex], scan: stopped)
    check(s.destinations.isEmpty && s.isLoading && s.selected == nil, "a closed open's answers are ignored")

    // P5. Ends: partial after the budget, nothing confirmed in time, and a failed listing.
    await scan.push([claude])
    scan.finish([claude], .partial); await yieldAgentLoop()
    check(!s.isLoading && s.destinations == [claude] && s.draft == "새 초안" && s.status.contains(partialList),
          "partial roster stays usable and says so: \(s.status)")
    s.refresh(); await yieldAgentLoop()
    check(!s.status.contains(partialList), "refreshing clears the partial hint")
    scan.finish([], .partial); await yieldAgentLoop()
    check(s.status == LiveAgentSession.noneConfirmed, "nothing confirmed in time: \(s.status)")
    s.refresh(); await yieldAgentLoop(); scan.finish(nil); await yieldAgentLoop()
    check(s.destinations.isEmpty && s.selected == nil && s.status.contains("불러오지 못했어요"), "failed listing: \(s.status)")
    s.close()
    await yieldAgentLoop()
    check(scan.sent.count == 1 && scan.plainCalls == 0, "progressive sends \(scan.sent.count)")

    // P6. Pin: picked as soon as a running listing confirms it, without waiting for other agents;
    // the complete roster keeps its approval; once dropped it is not picked again in this open.
    let pinScan = ScanTransport()
    let p = LiveAgentSession(speech: FakeSpeech(), transport: pinScan, available: { unlocked })
    p.pinnedMatch = { $0 == codex }
    p.open(draft: "테스트 돌려 줘"); await yieldAgentLoop()
    await pinScan.push([claude])
    check(p.selected == nil && !p.isPinned, "pin not yet confirmed")
    await pinScan.push([claude, codex])
    check(p.selected == codex && p.isPinned && !p.isPreselected && p.isLoading && p.approvalID == nil,
          "pin picked from a running listing")
    await waitArmed(p)
    guard let pinned = p.approvalID else { bail("pinned pick never armed: \(p.status)") }
    check(p.status.contains(LiveAgentSession.pinnedHint) && p.status.contains(more), "pinned while scanning: \(p.status)")
    pinScan.finish([claude, codex]); await yieldAgentLoop()
    check(p.selected == codex && p.isPinned && p.approvalID == pinned, "complete roster keeps the pinned pick and its approval")
    p.close(); p.open(draft: ""); await yieldAgentLoop()
    await pinScan.push([codex])
    check(p.selected == codex && p.isPinned, "pinned again on a new open")
    await pinScan.push([claude])
    check(p.selected == nil && !p.isPinned && p.status.contains("사라졌어요"), "dropped pin: \(p.status)")
    await pinScan.push([claude, codex])
    check(p.selected == nil && !p.isPinned, "a dropped pin is not picked again in this open")
    pinScan.finish([claude, codex], .partial); await yieldAgentLoop()
    check(p.selected == nil && !p.isPinned, "nor by the end of the listing")
    p.close(); p.open(draft: ""); await yieldAgentLoop()
    pinScan.finish([claude], .partial); await yieldAgentLoop()
    check(p.selected == nil && p.status != LiveAgentSession.pinMissing && p.status.contains(partialList),
          "a partial list is not proof the pin is missing: \(p.status)")
    p.close(); p.open(draft: ""); await yieldAgentLoop()
    pinScan.finish([codex], .partial); await yieldAgentLoop()
    check(p.selected == codex && p.isPinned, "a confirmed pin in a partial list is picked")
    p.close()
    await yieldAgentLoop()
    check(pinScan.sent.isEmpty, "pin never sends")
}
