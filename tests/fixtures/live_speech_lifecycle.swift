// Headless lifecycle checks for setup/LiveSpeech.swift. Compiled together with
// it by tests/test_live_speech.py. Uses a fake pipeline and fake permission:
// no microphone, no permission request, no speech model.
import AVFoundation
import Foundation
import Speech

func check(_ condition: @autoclosure () -> Bool, _ message: @autoclosure () -> String,
           line: UInt = #line) {
    if !condition() {
        FileHandle.standardError.write(Data("FAIL line \(line): \(message())\n".utf8))
        exit(1)
    }
}

@MainActor final class Gate {
    private var waiting: [CheckedContinuation<String?, Never>] = []
    var asked = 0
    func wait() async -> String? {
        asked += 1
        return await withCheckedContinuation { waiting.append($0) }
    }
    func open(_ result: String?) { let all = waiting; waiting = []; all.forEach { $0.resume(returning: result) } }
}

@MainActor final class FakePipeline: LiveSpeechPipeline {
    enum Begin { case succeed, hang, fail(String) }
    var beginMode = Begin.succeed
    var finalizeHangs = false
    var finalizeError = false
    var results: ((LiveSpeechSegment) -> Void)?
    var failure: ((String) -> Void)?
    var stopped = 0, cancelled = 0, finalized = 0
    /// Order of pipeline calls, to prove capture stops before finalizing.
    var calls: [String] = []
    private var beginWait: CheckedContinuation<Void, Never>?
    private var finalizeWait: CheckedContinuation<Void, Never>?
    var queuedOnFinalize: [LiveSpeechSegment] = []

    // Real sink and analyzer input stream, fed the way the audio tap feeds them.
    static let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: false)!
    let input: AsyncStream<AnalyzerInput>
    let sink: LiveSpeechAudioSink
    /// Buffers the analyzer actually received, counted when finalize drains the input.
    var drained = -1

    init() {
        let (stream, continuation) = AsyncStream<AnalyzerInput>.makeStream(bufferingPolicy: .bufferingOldest(64))
        input = stream
        sink = LiveSpeechAudioSink(from: Self.format, to: Self.format, continuation: continuation) { _ in }!
    }

    /// One tap callback; also used after release to model a late callback.
    /// sample 0 is exact digital silence; anything else is signal.
    func capture(_ count: Int = 1, sample: Int16 = 0) {
        for _ in 0..<count {
            let buffer = AVAudioPCMBuffer(pcmFormat: Self.format, frameCapacity: 160)!
            buffer.frameLength = 160
            for i in 0..<160 { buffer.int16ChannelData![0][i] = i == 80 ? sample : 0 }
            sink.consume(buffer)
        }
    }
    /// The real sink's counters, as the native pipeline reports them.
    var reportsLevel = true
    var inputLevel: LiveSpeechInputLevel? { reportsLevel ? sink.level : nil }

    func begin(results: @escaping @MainActor @Sendable (LiveSpeechSegment) -> Void,
               failure: @escaping @MainActor @Sendable (String) -> Void) async throws {
        calls.append("begin")
        self.results = results; self.failure = failure
        switch beginMode {
        case .succeed: return
        case .fail(let reason): throw LiveSpeechFailure(reason)
        case .hang: await withCheckedContinuation { beginWait = $0 }
        }
    }
    func releaseBegin() { beginWait?.resume(); beginWait = nil }
    func stopInput() { stopped += 1; calls.append("stop"); sink.close() }
    func finalize() async throws {
        finalized += 1; calls.append("finalize")
        var count = 0
        for await _ in input { count += 1 }   // ends only because the input was sealed
        drained = count
        for segment in queuedOnFinalize { results?(segment) }
        if finalizeHangs { await withCheckedContinuation { finalizeWait = $0 } }
        if finalizeError { throw LiveSpeechFailure("x") }
    }
    func releaseFinalize() { finalizeWait?.resume(); finalizeWait = nil }
    func cancel() { cancelled += 1; calls.append("cancel"); sink.close() }
    func say(_ text: String, final: Bool, at start: Double = 0, to end: Double = .nan) {
        results?(LiveSpeechSegment(start: start, end: end, isFinal: final, text: text))
    }
}

@MainActor final class Rig {
    let gate = Gate()
    var useGate = false
    var willPrompt = false
    var promptChecks = 0
    var denial: String?
    var pipelines: [FakePipeline] = []
    var configure: (FakePipeline) -> Void = { _ in }
    var permissionCalls = 0
    lazy var speech = LiveSpeech(environment: environment)
    var environment: LiveSpeechEnvironment {
        var env = LiveSpeechEnvironment(
            microphoneAccess: { [unowned self] in
                self.permissionCalls += 1
                return self.useGate ? await self.gate.wait() : self.denial
            },
            makePipeline: { [unowned self] in
                let pipeline = FakePipeline(); self.configure(pipeline); self.pipelines.append(pipeline); return pipeline
            },
            microphoneWillPrompt: { [unowned self] in self.promptChecks += 1; return self.willPrompt })
        env.prepareTimeout = prepareTimeout; env.recordingLimit = recordingLimit; env.finalizeTimeout = finalizeTimeout
        env.permissionTimeout = permissionTimeout; env.inputCertainty = inputCertainty
        return env
    }
    var permissionTimeout: Duration = .seconds(30)
    var inputCertainty: Duration = .seconds(1)
    var prepareTimeout: Duration = .seconds(30)
    var recordingLimit: Duration = .seconds(30)
    var finalizeTimeout: Duration = .seconds(30)
    var events: [LiveSpeechEvent] = []
    func start() { speech.start { [unowned self] in self.events.append($0) } }
    var pipeline: FakePipeline { pipelines.last! }
    var terminals: [LiveSpeechEvent] {
        events.filter { if case .final = $0 { return true }; if case .unavailable = $0 { return true }; return false }
    }
}

@MainActor func settle(_ ms: Int = 30) async { try? await Task.sleep(for: .milliseconds(ms)) }
/// A real timer's end, however busy the machine is; then a moment for anything after it.
@MainActor func ended(_ rig: Rig) async {
    for _ in 0..<1_000 where rig.terminals.isEmpty { await settle(5) }
    await settle()
}

@MainActor func run() async {
    // Happy path: partials preview, finals combine, exactly one final after release.
    do {
        let rig = Rig(); rig.start(); await settle()
        check(rig.events == [.preparing, .listening], "\(rig.events)")
        rig.pipeline.say("안녕", final: false, at: 0)
        rig.pipeline.say("안녕하세요", final: true, at: 0)
        rig.pipeline.say("해조", final: false, at: 1.2)
        rig.pipeline.say("해조야 문서", final: true, at: 1.2)
        rig.pipeline.say("열어", final: false, at: 2.5)
        rig.pipeline.queuedOnFinalize = [LiveSpeechSegment(start: 2.5, isFinal: true, text: " 열어 줘\n")]
        rig.speech.finish(); rig.speech.finish()
        await settle()
        check(rig.pipeline.stopped == 1, "stopInput once")
        check(rig.events == [.preparing, .listening, .partial("안녕"), .partial("안녕하세요"),
                             .partial("안녕하세요 해조"), .partial("안녕하세요 해조야 문서"),
                             .partial("안녕하세요 해조야 문서 열어"), .final("안녕하세요 해조야 문서 열어 줘")], "\(rig.events)")
        check(rig.pipeline.finalized == 1 && rig.pipeline.cancelled >= 1 && !rig.speech.isActive, "torn down")
        rig.pipeline.say("늦은 결과", final: true, at: 9); rig.pipeline.failure?("overflow"); rig.speech.finish()
        await settle()
        check(rig.terminals.count == 1 && rig.events.count == 8, "late callbacks ignored: \(rig.events)")
    }
    // Partial is never promoted: volatile text that never finalizes fails the press.
    do {
        let rig = Rig(); rig.start(); await settle()
        rig.pipeline.say("미확정", final: false, at: 0, to: 1); rig.speech.finish(); await settle()
        check(rig.events.last == .unavailable("unfinalized_speech") && rig.terminals.count == 1, "\(rig.events)")
        let quiet = Rig(); quiet.start(); await settle(); quiet.speech.finish(); await settle()
        check(quiet.events == [.preparing, .listening, .unavailable("no_speech")], "\(quiet.events)")
    }
    // Trailing Korean negation that never finalizes is not dropped silently.
    do {
        let rig = Rig(); rig.start(); await settle()
        rig.pipeline.say("문서 열어", final: true, at: 0, to: 1.0)
        rig.pipeline.say("주지 마", final: false, at: 1.0, to: 1.8)
        rig.speech.finish(); await settle()
        check(rig.events.last == .unavailable("unfinalized_speech"), "\(rig.events)")
        check(!rig.events.contains(.final("문서 열어")), "no final without the negation")
    }
    // The same negation finalized during finalize is part of the final.
    do {
        let rig = Rig(); rig.start(); await settle()
        rig.pipeline.say("문서 열어", final: true, at: 0, to: 1.0)
        rig.pipeline.say("주지", final: false, at: 1.0, to: 1.8)
        rig.pipeline.queuedOnFinalize = [LiveSpeechSegment(start: 1.0, end: 1.8, isFinal: true, text: "주지 마")]
        rig.speech.finish(); await settle()
        check(rig.events.last == .final("문서 열어 주지 마"), "\(rig.events)")
    }
    // Release stops capture instantly: inside finish(), before it returns and
    // before finalizing. Late tap callbacks never reach the analyzer; only
    // audio captured before release is drained.
    do {
        let rig = Rig(); rig.start(); await settle()
        let p = rig.pipeline
        p.capture(3)
        p.say("열어", final: false, at: 0, to: 0.5)
        rig.speech.finish()
        check(p.stopped == 1 && p.sink.isClosed && p.finalized == 0, "sealed synchronously on release")
        check(p.calls == ["begin", "stop"], "\(p.calls)")
        p.capture(5)                                    // late callbacks after release
        p.say("열지 마", final: true, at: 0, to: 0.9)    // result for audio captured before release
        await settle()
        check(p.calls == ["begin", "stop", "finalize", "cancel"], "\(p.calls)")
        check(p.drained == 3, "only pre-release audio drained: \(p.drained)")
        check(rig.events == [.preparing, .listening, .partial("열어"), .final("열지 마")], "\(rig.events)")
    }
    // No timer or tail: release is instant even with a long finalize timeout.
    do {
        let rig = Rig(); rig.finalizeTimeout = .seconds(60); rig.configure = { $0.finalizeHangs = true }
        rig.start(); await settle()
        let started = ContinuousClock.now
        rig.speech.finish()
        check(rig.pipeline.stopped == 1 && ContinuousClock.now - started < .milliseconds(20), "instant stop")
        await settle()
        rig.speech.cancel(); rig.pipeline.releaseFinalize(); await settle()
        check(rig.terminals.isEmpty, "cancel during finalize is silent")
    }
    // Cancel while listening seals capture immediately and stays silent.
    do {
        let rig = Rig(); rig.start(); await settle()
        let p = rig.pipeline
        p.capture(2); rig.speech.cancel()
        check(p.sink.isClosed && p.cancelled == 1 && p.stopped == 0 && p.finalized == 0, "cancel seals")
        p.capture(4); p.say("유령", final: true); await settle()
        check(rig.events == [.preparing, .listening], "\(rig.events)")
    }
    // Rapid restart while listening and while finalizing: the old capture is
    // sealed at once, the old press never finalizes or speaks again.
    do {
        let rig = Rig(); rig.configure = { $0.finalizeHangs = true }
        var first: [LiveSpeechEvent] = []
        rig.speech.start { first.append($0) }; await settle()
        let a = rig.pipeline
        a.capture(2)
        rig.start()
        check(a.sink.isClosed && a.cancelled == 1 && a.finalized == 0, "restart while listening seals old capture")
        await settle()
        let b = rig.pipeline
        b.capture(1); b.say("둘", final: true); rig.speech.finish()
        check(b.sink.isClosed && b.stopped == 1, "release seals")
        await settle()
        rig.start()
        check(b.cancelled == 1, "restart while finalizing cancels")
        b.releaseFinalize(); a.capture(1); b.capture(1); await settle()
        let c = rig.pipeline
        c.finalizeHangs = false
        c.say("셋", final: true); rig.speech.finish(); await settle()
        check(first == [.preparing, .listening], "\(first)")
        check(rig.terminals == [.final("셋")] && rig.pipelines.count == 3, "\(rig.events)")
    }
    // A later final for the same start replaces the earlier one; out of order starts sort.
    do {
        var t = LiveSpeechTranscript()
        _ = t.apply(.init(start: 2, isFinal: true, text: "둘"))
        _ = t.apply(.init(start: 0, isFinal: true, text: "하나"))
        _ = t.apply(.init(start: 2, isFinal: true, text: "두울"))
        _ = t.apply(.init(start: .nan, isFinal: true, text: "셋"))
        check(t.finalText == "하나 두울 셋", t.finalText)
        check(t.apply(.init(start: 5, isFinal: false, text: "  ")) == .unchanged, "blank volatile")
        var big = LiveSpeechTranscript()
        check(big.apply(.init(start: 0, isFinal: false, text: String(repeating: "가", count: LiveSpeechTranscript.characterLimit + 1))) == .overflow, "char limit")
        check(LiveSpeechTranscript.clean("a\u{0}b\u{7}") == "a b", "controls removed")
        var pending = LiveSpeechTranscript()
        _ = pending.apply(.init(start: 0, end: 2.0, isFinal: false, text: "안 가"))
        _ = pending.apply(.init(start: 0, end: 1.0, isFinal: true, text: "안"))
        check(pending.hasUnfinalizedSpeech && pending.volatile.isEmpty, "earlier final does not cover later speech")
        _ = pending.apply(.init(start: 1.0, end: 1.98, isFinal: true, text: "가"))
        check(!pending.hasUnfinalizedSpeech && pending.finalText == "안 가", "covered within tolerance")
        _ = pending.apply(.init(start: 2, isFinal: false, text: "더"))
        _ = pending.apply(.init(start: 2, isFinal: true, text: "더"))
        check(!pending.hasUnfinalizedSpeech, "unknown ends: any final covers")
        _ = pending.apply(.init(start: 3, end: 4, isFinal: false, text: "말"))
        _ = pending.apply(.init(start: 3, end: 4, isFinal: false, text: " "))
        check(!pending.hasUnfinalizedSpeech, "volatile retracted to nothing")
    }
    // Permission denied: no pipeline, one unavailable.
    do {
        let rig = Rig(); rig.denial = "microphone_denied"; rig.start(); await settle()
        check(rig.events == [.preparing, .unavailable("microphone_denied")] && rig.pipelines.isEmpty, "\(rig.events)")
        rig.speech.finish(); rig.speech.cancel(); await settle()
        check(rig.events.count == 2, "nothing after terminal")
    }
    // Cancel while the permission prompt is up, then the user allows: nothing happens.
    do {
        let rig = Rig(); rig.useGate = true; rig.start(); await settle()
        rig.speech.cancel(); rig.gate.open(nil); await settle()
        check(rig.events == [.preparing] && rig.pipelines.isEmpty && !rig.speech.isActive, "\(rig.events)")
    }
    // Rapid restart: the first press's late permission answer is ignored.
    do {
        let rig = Rig(); rig.useGate = true
        var first: [LiveSpeechEvent] = []
        rig.speech.start { first.append($0) }; await settle()
        rig.start(); await settle()
        check(rig.gate.asked == 2, "asked twice")
        rig.gate.open(nil); await settle()
        check(first == [.preparing], "old press silent: \(first)")
        check(rig.events == [.preparing, .listening] && rig.pipelines.count == 1, "\(rig.events) \(rig.pipelines.count)")
        rig.pipeline.say("새 누름", final: true); rig.speech.finish(); await settle()
        check(rig.events.last == .final("새 누름") && first == [.preparing], "\(rig.events)")
    }
    // Restart while listening cancels the old pipeline; its late results go nowhere.
    do {
        let rig = Rig(); rig.start(); await settle()
        let old = rig.pipeline
        old.say("이전", final: true)
        rig.start(); await settle()
        check(old.cancelled >= 1 && rig.pipelines.count == 2, "old cancelled")
        old.say("이전 늦은", final: true, at: 3); old.failure?("overflow")
        rig.pipeline.say("현재", final: true); rig.speech.finish(); await settle()
        check(rig.events == [.preparing, .listening, .partial("이전"), .preparing, .listening, .partial("현재"), .final("현재")], "\(rig.events)")
    }
    // Cancel during listening: teardown, then stale results and failures are dropped.
    do {
        let rig = Rig(); rig.start(); await settle()
        rig.speech.cancel()
        check(rig.pipeline.cancelled == 1, "cancelled pipeline")
        rig.pipeline.say("유령", final: true); rig.pipeline.failure?("analyzer_failed"); rig.speech.finish(); await settle()
        check(rig.events == [.preparing, .listening], "\(rig.events)")
    }
    // Cancel during finalization: no final even when finalize returns later.
    do {
        let rig = Rig(); rig.configure = { $0.finalizeHangs = true }; rig.start(); await settle()
        rig.pipeline.say("말", final: true); rig.speech.finish(); await settle()
        rig.speech.cancel(); rig.pipeline.releaseFinalize(); await settle()
        check(rig.events == [.preparing, .listening, .partial("말")], "\(rig.events)")
    }
    // Release before listening.
    do {
        let rig = Rig(); rig.configure = { $0.beginMode = .hang }; rig.start(); await settle()
        rig.speech.finish(); rig.pipeline.releaseBegin(); await settle()
        check(rig.events == [.preparing, .unavailable("released_early")] && rig.pipeline.cancelled >= 1, "\(rig.events)")
    }
    // Begin failure carries its reason; unknown errors become analyzer_failed.
    do {
        let rig = Rig(); rig.configure = { $0.beginMode = .fail("model_unavailable") }; rig.start(); await settle()
        check(rig.events == [.preparing, .unavailable("model_unavailable")], "\(rig.events)")
    }
    // Timeouts and limits fail closed and suppress what arrives afterwards.
    do {
        let rig = Rig(); rig.prepareTimeout = .milliseconds(60); rig.configure = { $0.beginMode = .hang }
        rig.start(); await ended(rig); rig.pipeline.releaseBegin(); await settle()
        check(rig.events == [.preparing, .unavailable("prepare_timeout")], "prepare timeout \(rig.events)")
    }
    do {
        let rig = Rig(); rig.recordingLimit = .milliseconds(60); rig.start(); await ended(rig)
        check(rig.events == [.preparing, .listening, .unavailable("too_long")] && rig.pipeline.cancelled >= 1, "\(rig.events)")
    }
    do {
        let rig = Rig(); rig.finalizeTimeout = .milliseconds(60); rig.configure = { $0.finalizeHangs = true }
        rig.start(); await settle(); rig.pipeline.say("끝", final: true); rig.speech.finish(); await ended(rig)
        rig.pipeline.releaseFinalize(); await settle()
        check(rig.events == [.preparing, .listening, .partial("끝"), .unavailable("timeout")], "\(rig.events)")
    }
    // Finalize error fails closed even with final segments collected.
    do {
        let rig = Rig(); rig.configure = { $0.finalizeError = true }; rig.start(); await settle()
        rig.pipeline.say("있음", final: true); rig.speech.finish(); await settle()
        check(rig.events.last == .unavailable("analyzer_failed") && rig.terminals.count == 1, "\(rig.events)")
    }
    // Pipeline overflow while listening, and transcript overflow.
    do {
        let rig = Rig(); rig.start(); await settle()
        rig.pipeline.failure?("overflow"); rig.speech.finish(); await settle()
        check(rig.events == [.preparing, .listening, .unavailable("overflow")] && rig.pipeline.finalized == 0, "\(rig.events)")
        let rig2 = Rig(); rig2.start(); await settle()
        for i in 0...LiveSpeechTranscript.segmentLimit { rig2.pipeline.say("가", final: true, at: Double(i)) }
        check(rig2.terminals == [.unavailable("overflow")], "\(rig2.terminals)")
    }
    // A receiver that cancels or restarts from inside its callback.
    do {
        let rig = Rig()
        var seen: [LiveSpeechEvent] = []
        rig.speech.start { event in seen.append(event); if event == .listening { rig.speech.cancel() } }
        await settle(); rig.pipeline.say("무시", final: true); await settle()
        check(seen == [.preparing, .listening], "\(seen)")
        var second: [LiveSpeechEvent] = []
        rig.speech.start { event in second.append(event); if event == .preparing { rig.speech.cancel() } }
        await settle()
        check(second == [.preparing] && rig.permissionCalls == 1, "\(second) \(rig.permissionCalls)")
    }
    // Permission is asked only on start, never at construction.
    do {
        let rig = Rig(); _ = rig.speech; await settle()
        check(rig.permissionCalls == 0 && rig.promptChecks == 0 && rig.pipelines.isEmpty, "no permission at init")
    }
    await firstUseChecks()
    await inputLevelChecks()
    // Reason codes are unique snake_case English.
    check(Set(LiveSpeechReason.all).count == LiveSpeechReason.all.count, "unique reasons")
    check(LiveSpeechReason.all.allSatisfy { $0.range(of: "^[a-z_]+$", options: .regularExpression) != nil }, "codes")
    audioChecks()
    print("live-speech-lifecycle-pass")
}

// First use: the system microphone prompt is up while the press is held.
@MainActor func firstUseChecks() async {
    // Release while the prompt is unanswered: its own reason, not released_early.
    // A grant afterwards (stale) starts nothing; the next press starts from scratch.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true; rig.start(); await settle()
        check(rig.events == [.preparing] && rig.permissionCalls == 1 && rig.promptChecks == 1, "\(rig.events)")
        rig.speech.finish()
        check(rig.events == [.preparing, .unavailable("released_during_permission")] && !rig.speech.isActive, "\(rig.events)")
        rig.gate.open(nil); await settle()
        check(rig.events.count == 2 && rig.pipelines.isEmpty, "stale grant starts nothing: \(rig.events)")
        rig.speech.finish(); rig.speech.cancel(); await settle()
        check(rig.events.count == 2, "nothing after terminal")
        rig.useGate = false; rig.willPrompt = false
        rig.start(); await settle()
        check(rig.permissionCalls == 2 && rig.events.suffix(2) == [.preparing, .listening], "new press asks again: \(rig.events)")
        rig.pipeline.say("다시", final: true); rig.speech.finish(); await settle()
        check(rig.terminals == [.unavailable("released_during_permission"), .final("다시")], "\(rig.terminals)")
    }
    // A stale denial after release is also ignored.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true; rig.start(); await settle()
        rig.speech.finish(); rig.gate.open("microphone_denied"); await settle()
        check(rig.terminals == [.unavailable("released_during_permission")] && rig.pipelines.isEmpty, "\(rig.events)")
    }
    // Held through the prompt and granted: listening starts within the same press.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true; rig.start(); await settle()
        rig.gate.open(nil); await settle()
        check(rig.events == [.preparing, .listening] && rig.pipelines.count == 1, "\(rig.events)")
        rig.pipeline.say("허용 후", final: true); rig.speech.finish(); await settle()
        check(rig.events.last == .final("허용 후"), "\(rig.events)")
    }
    // Held through the prompt but denied: the denial reason, no pipeline.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true; rig.start(); await settle()
        rig.gate.open("microphone_denied"); await settle()
        check(rig.events == [.preparing, .unavailable("microphone_denied")] && rig.pipelines.isEmpty, "\(rig.events)")
    }
    // Granted, then released while the recognizer starts: released_early.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true; rig.configure = { $0.beginMode = .hang }
        rig.start(); await settle(); rig.gate.open(nil); await settle()
        rig.speech.finish(); rig.pipeline.releaseBegin(); await settle()
        check(rig.events == [.preparing, .unavailable("released_early")] && rig.pipeline.cancelled >= 1, "\(rig.events)")
    }
    // An unanswered prompt has its own bound and reason; a late grant then does nothing.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true; rig.permissionTimeout = .milliseconds(60)
        rig.start(); await settle(150)
        check(rig.events == [.preparing, .unavailable("permission_timeout")] && !rig.speech.isActive, "\(rig.events)")
        rig.gate.open(nil); await settle()
        check(rig.events.count == 2 && rig.pipelines.isEmpty, "late grant after timeout: \(rig.events)")
    }
    // Time spent on the prompt does not use the start-up budget, which then
    // starts counting from the grant and reports prepare_timeout, not too_long.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true
        rig.prepareTimeout = .milliseconds(80); rig.permissionTimeout = .seconds(5)
        rig.start(); await settle(160)
        check(rig.events == [.preparing], "prompt time is not prepare time: \(rig.events)")
        rig.gate.open(nil); await settle()
        check(rig.events == [.preparing, .listening], "\(rig.events)")
        rig.speech.cancel()
        let slow = Rig(); slow.useGate = true; slow.willPrompt = true; slow.configure = { $0.beginMode = .hang }
        slow.prepareTimeout = .milliseconds(80); slow.permissionTimeout = .seconds(5)
        slow.start(); await settle(160); slow.gate.open(nil); await settle(200)
        check(slow.events == [.preparing, .unavailable("prepare_timeout")] && slow.pipeline.cancelled >= 1, "\(slow.events)")
        slow.pipeline.releaseBegin(); await settle()
        check(slow.events.count == 2, "late begin ignored")
    }
    // Cancel or restart while the prompt is up: silent, and the answer is ignored.
    do {
        let rig = Rig(); rig.useGate = true; rig.willPrompt = true; rig.start(); await settle()
        rig.speech.cancel(); rig.gate.open(nil); await settle()
        check(rig.events == [.preparing] && rig.pipelines.isEmpty && !rig.speech.isActive, "\(rig.events)")
        let again = Rig(); again.useGate = true; again.willPrompt = true
        var first: [LiveSpeechEvent] = []
        again.speech.start { first.append($0) }; await settle()
        again.willPrompt = false; again.start(); await settle()
        again.gate.open(nil); await settle()
        check(first == [.preparing] && again.events == [.preparing, .listening] && again.pipelines.count == 1,
              "\(first) \(again.events)")
        again.speech.cancel()
    }
    // Without a prompt the old behavior holds: release before listening is released_early.
    do {
        let rig = Rig(); rig.useGate = true; rig.start(); await settle()
        rig.speech.finish(); rig.gate.open(nil); await settle()
        check(rig.events == [.preparing, .unavailable("released_early")] && rig.pipelines.isEmpty, "\(rig.events)")
    }
}

// No text: the input is named only when certain; audio is never altered.
@MainActor func inputLevelChecks() async {
    // Held long enough and the device delivered nothing at all.
    do {
        let rig = Rig(); rig.inputCertainty = .milliseconds(50); rig.start(); await settle(120)
        rig.speech.finish(); await settle()
        check(rig.events == [.preparing, .listening, .unavailable("no_audio_input")], "\(rig.events)")
    }
    // A short press with nothing delivered is not certain: no_speech.
    do {
        let rig = Rig(); rig.inputCertainty = .seconds(5); rig.start(); await settle()
        rig.speech.finish(); await settle()
        check(rig.events.last == .unavailable("no_speech"), "\(rig.events)")
    }
    // Long enough exact-zero audio before release: silent_input. Late audio after release is not counted.
    do {
        let rig = Rig(); rig.inputCertainty = .milliseconds(50); rig.start(); await settle()
        rig.pipeline.capture(10)                      // 100 ms of exact zeros
        rig.speech.finish(); rig.pipeline.capture(5, sample: 900); await settle()
        check(rig.events.last == .unavailable("silent_input") && rig.pipeline.drained == 10, "\(rig.events)")
    }
    // Too little zero audio to be sure: no_speech.
    do {
        let rig = Rig(); rig.inputCertainty = .milliseconds(500); rig.start(); await settle()
        rig.pipeline.capture(3); rig.speech.finish(); await settle()
        check(rig.events.last == .unavailable("no_speech"), "\(rig.events)")
    }
    // Real signal but nothing recognized: no_speech, never blamed on the device.
    do {
        let rig = Rig(); rig.inputCertainty = .milliseconds(50); rig.start(); await settle(120)
        rig.pipeline.capture(9); rig.pipeline.capture(1, sample: 1); rig.speech.finish(); await settle()
        check(rig.events.last == .unavailable("no_speech"), "\(rig.events)")
    }
    // Recognized text always wins, even over all-zero audio: nothing is blocked.
    do {
        let rig = Rig(); rig.inputCertainty = .milliseconds(10); rig.start(); await settle()
        rig.pipeline.capture(10); rig.pipeline.say("들림", final: true); rig.speech.finish(); await settle()
        check(rig.events.last == .final("들림"), "\(rig.events)")
        let pending = Rig(); pending.inputCertainty = .milliseconds(10); pending.start(); await settle(60)
        pending.pipeline.say("미확정", final: false, at: 0, to: 1); pending.speech.finish(); await settle()
        check(pending.events.last == .unavailable("unfinalized_speech"), "\(pending.events)")
    }
    // A pipeline that cannot report its input keeps the old answer.
    do {
        let rig = Rig(); rig.inputCertainty = .milliseconds(10); rig.configure = { $0.reportsLevel = false }
        rig.start(); await settle(60); rig.speech.finish(); await settle()
        check(rig.events.last == .unavailable("no_speech"), "\(rig.events)")
    }
    // The decision itself.
    let sec = Duration.seconds(1)
    check(LiveSpeech.emptyReason(nil, listened: .seconds(9), certainty: sec) == "no_speech", "unknown level")
    check(LiveSpeech.emptyReason(.init(seconds: 0, heardSignal: false), listened: .seconds(2), certainty: sec) == "no_audio_input", "no audio")
    check(LiveSpeech.emptyReason(.init(seconds: 0, heardSignal: false), listened: .milliseconds(999), certainty: sec) == "no_speech", "short hold")
    check(LiveSpeech.emptyReason(.init(seconds: 1.0, heardSignal: false), listened: .seconds(2), certainty: sec) == "silent_input", "zeros")
    check(LiveSpeech.emptyReason(.init(seconds: 0.99, heardSignal: false), listened: .seconds(2), certainty: sec) == "no_speech", "few zeros")
    check(LiveSpeech.emptyReason(.init(seconds: 3, heardSignal: true), listened: .seconds(3), certainty: sec) == "no_speech", "signal")
    // Exact-zero detection across sample layouts.
    let layouts: [AVAudioFormat] = [
        AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48000, channels: 2, interleaved: false)!,
        AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48000, channels: 2, interleaved: true)!,
        AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: false)!,
        AVAudioFormat(commonFormat: .pcmFormatInt32, sampleRate: 16000, channels: 2, interleaved: false)!]
    for format in layouts {
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 64)!
        buffer.frameLength = 64
        let pointers = format.isInterleaved ? 1 : Int(format.channelCount)
        let samples = 64 * (format.isInterleaved ? Int(format.channelCount) : 1)
        func set(_ value: Int, at index: Int, channel: Int) {
            if let f = buffer.floatChannelData { f[channel][index] = Float(value) / 1000 }
            else if let i = buffer.int16ChannelData { i[channel][index] = Int16(value) }
            else if let i = buffer.int32ChannelData { i[channel][index] = Int32(value) }
        }
        for c in 0..<pointers { for i in 0..<samples { set(0, at: i, channel: c) } }
        check(!LiveSpeechAudioSink.hasSignal(buffer), "zeros \(format)")
        set(1, at: samples - 1, channel: pointers - 1)
        check(LiveSpeechAudioSink.hasSignal(buffer), "last sample \(format)")
    }
}

func sine(_ format: AVAudioFormat, frames: AVAudioFrameCount) -> AVAudioPCMBuffer {
    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames)!
    buffer.frameLength = frames
    for channel in 0..<Int(format.channelCount) {
        for i in 0..<Int(frames) { buffer.floatChannelData![channel][i] = Float(sin(Double(i) * 0.05) * 0.5) }
    }
    return buffer
}

final class Box: @unchecked Sendable { var reasons: [String] = [] }

// Buffer conversion and the input queue, with synthetic PCM only.
func audioChecks() {
    let source = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48000, channels: 2, interleaved: false)!
    let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: false)!
    let converter = AVAudioConverter(from: source, to: target)!
    var total: AVAudioFrameCount = 0
    for _ in 0..<20 {
        let out = LiveSpeechAudioSink.convert(sine(source, frames: 4800), with: converter, to: target)
        check(out != nil && out!.format == target, "converted")
        total += out!.frameLength
    }
    check(abs(Int(total) - 32000) < 400, "16k frame count \(total)")
    let empty = AVAudioPCMBuffer(pcmFormat: source, frameCapacity: 16)!
    check(LiveSpeechAudioSink.convert(empty, with: converter, to: target) == nil, "empty buffer rejected")

    // Nobody reads the stream: the queue fills, overflow is reported once, later buffers are dropped.
    let (stream, continuation) = AsyncStream<AnalyzerInput>.makeStream(bufferingPolicy: .bufferingOldest(4))
    let box = Box()
    let sink = LiveSpeechAudioSink(from: source, to: target, continuation: continuation) { box.reasons.append($0) }!
    for _ in 0..<10 { sink.consume(sine(source, frames: 4800)) }
    check(box.reasons == ["overflow"] && sink.isClosed, "overflow once \(box.reasons)")
    _ = stream

    // Closed sink ignores audio and ends the stream exactly once.
    let (stream2, continuation2) = AsyncStream<AnalyzerInput>.makeStream(bufferingPolicy: .bufferingOldest(64))
    let sink2 = LiveSpeechAudioSink(from: source, to: target, continuation: continuation2) { box.reasons.append($0) }!
    sink2.consume(sine(source, frames: 4800)); sink2.close(); sink2.close(); sink2.consume(sine(source, frames: 4800))
    let counted = CountBox()
    let done = DispatchSemaphore(value: 0)
    Task.detached { for await _ in stream2 { counted.add() }; done.signal() }
    check(done.wait(timeout: .now() + 2) == .success && counted.value == 1, "one buffer then end, got \(counted.value)")

    // AnalyzerInput only accepts 16-bit samples: any other target is refused up front.
    let (_, floatContinuation) = AsyncStream<AnalyzerInput>.makeStream()
    check(LiveSpeechAudioSink(from: target, to: source, continuation: floatContinuation) { _ in } == nil, "float target refused")

    // Already in the analyzer format: no converter, the owned buffer passes through.
    let (stream3, continuation3) = AsyncStream<AnalyzerInput>.makeStream(bufferingPolicy: .bufferingOldest(8))
    let box3 = Box()
    let same = LiveSpeechAudioSink(from: target, to: target, continuation: continuation3) { box3.reasons.append($0) }!
    check(!same.convertsAudio && sink.convertsAudio, "pass-through only for identical formats")
    let pcm16 = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: 160)!
    pcm16.frameLength = 160
    same.consume(pcm16); same.close()
    let frames = FrameBox()
    let done3 = DispatchSemaphore(value: 0)
    Task.detached { for await input in stream3 { frames.add(Int(input.bufferDuration.seconds * 16000 + 0.5)) }; done3.signal() }
    check(done3.wait(timeout: .now() + 2) == .success && frames.values == [160] && box3.reasons.isEmpty, "\(frames.values)")

    // A buffer in a different format than prepared (device change) fails closed once.
    let (stream4, continuation4) = AsyncStream<AnalyzerInput>.makeStream(bufferingPolicy: .bufferingOldest(8))
    let box4 = Box()
    let strict = LiveSpeechAudioSink(from: source, to: target, continuation: continuation4) { box4.reasons.append($0) }!
    let other = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 44100, channels: 1, interleaved: false)!
    strict.consume(sine(other, frames: 441)); strict.consume(sine(source, frames: 4800))
    check(box4.reasons == ["microphone_unavailable"] && strict.isClosed, "\(box4.reasons)")
    _ = stream4
    // Same for pass-through, where nothing else would notice the mismatch.
    let (stream5, continuation5) = AsyncStream<AnalyzerInput>.makeStream(bufferingPolicy: .bufferingOldest(8))
    let box5 = Box()
    let through = LiveSpeechAudioSink(from: target, to: target, continuation: continuation5) { box5.reasons.append($0) }!
    let narrow = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 8000, channels: 1, interleaved: false)!
    let wrong = AVAudioPCMBuffer(pcmFormat: narrow, frameCapacity: 80)!
    wrong.frameLength = 80
    through.consume(wrong)
    check(box5.reasons == ["microphone_unavailable"] && through.isClosed, "pass-through mismatch \(box5.reasons)")
    _ = stream5

    let ko = Locale(identifier: "ko-KR")
    check(NativeLiveSpeechPipeline.matchInstalledKorean(ko, installed: [Locale(identifier: "en-US"), ko]) == ko, "installed ko")
    check(NativeLiveSpeechPipeline.matchInstalledKorean(ko, installed: [Locale(identifier: "en-US")]) == nil, "not installed")
    check(NativeLiveSpeechPipeline.matchInstalledKorean(nil, installed: [ko]) == nil, "unsupported")
    let en = Locale(identifier: "en-US")
    check(NativeLiveSpeechPipeline.matchInstalledKorean(en, installed: [en]) == nil, "only Korean")
}

final class FrameBox: @unchecked Sendable {
    private let lock = NSLock(); private var frames: [Int] = []
    func add(_ count: Int) { lock.withLock { frames.append(count) } }
    var values: [Int] { lock.withLock { frames } }
}

final class CountBox: @unchecked Sendable {
    private let lock = NSLock(); private var count = 0
    func add() { lock.withLock { count += 1 } }
    var value: Int { lock.withLock { count } }
}

Task { @MainActor in
    await run()
    exit(0)
}
dispatchMain()
