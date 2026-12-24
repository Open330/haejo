import AVFoundation
import Foundation
import Speech

// Opt-in Korean push-to-talk dictation for the Haejo menu app.
//
// Everything runs on this Mac: AVAudioEngine captures the microphone and
// SpeechAnalyzer with DictationTranscriber (.progressiveShortDictation)
// transcribes it. Only an already installed ko-KR model is used; nothing is
// downloaded, installed or reserved, and no network recognizer is involved.
// Audio and transcripts are never logged.
//
// One press is start(_:) ... finish() (or cancel()). Each press delivers
// .preparing, then .listening, then any number of .partial(_:) previews, then
// exactly one terminal event: .final(text) or .unavailable(reason). cancel()
// and a new start(_:) end the press silently: the old receiver hears nothing
// more. Partial text is a preview only and never becomes the final text.
// finish() stops capture and seals the input synchronously, before it
// returns; only audio captured before release is then finalized. Speech that
// never finalizes fails the press with unfinalized_speech rather than being
// dropped or taken from the preview.

enum LiveSpeechEvent: Equatable, Sendable {
    case preparing
    case listening
    case partial(String)
    case final(String)
    case unavailable(String)
}

/// Stable English codes carried by LiveSpeechEvent.unavailable; the UI translates them.
enum LiveSpeechReason {
    static let microphoneDenied = "microphone_denied"
    static let microphoneRestricted = "microphone_restricted"
    static let microphoneUsageMissing = "microphone_usage_description_missing"
    static let microphoneUnavailable = "microphone_unavailable"
    static let audioInterrupted = "audio_interrupted"
    static let modelUnavailable = "model_unavailable"
    static let analyzerFailed = "analyzer_failed"
    static let releasedEarly = "released_early"
    static let noSpeech = "no_speech"
    static let timeout = "timeout"
    static let tooLong = "too_long"
    static let overflow = "overflow"
    /// Speech was heard but never finalized; it is neither dropped nor
    /// promoted from the preview, so the press fails instead.
    static let unfinalizedSpeech = "unfinalized_speech"

    static let all = [microphoneDenied, microphoneRestricted, microphoneUsageMissing, microphoneUnavailable,
                      audioInterrupted, modelUnavailable, analyzerFailed, releasedEarly, noSpeech,
                      timeout, tooLong, overflow, unfinalizedSpeech]
}

struct LiveSpeechFailure: Error, Equatable {
    let reason: String
    init(_ reason: String) { self.reason = reason }
}

/// One transcriber result: the audio range it covers in seconds (end may be
/// unknown), whether it is final, and its text.
struct LiveSpeechSegment: Sendable, Equatable {
    let start: Double
    let end: Double
    let isFinal: Bool
    let text: String

    init(start: Double, end: Double = .nan, isFinal: Bool, text: String) {
        self.start = start
        self.end = end
        self.isFinal = isFinal
        self.text = text
    }
}

/// Folds transcriber results into one utterance. Final segments are kept by
/// audio start time (a later final for the same start replaces the earlier
/// one); the volatile tail is only ever shown, never returned as final text.
/// Volatile speech that no final has covered yet stays pending, so a press
/// whose trailing words (for example a Korean negation) never finalized can
/// fail instead of silently losing them.
struct LiveSpeechTranscript {
    static let characterLimit = 2000
    static let segmentLimit = 256
    /// Seconds a final may end before a volatile result and still cover it.
    static let coverageTolerance = 0.05

    enum Outcome: Equatable { case unchanged, changed(String), overflow }

    private(set) var finals: [(start: Double, text: String)] = []
    private(set) var volatile = ""
    /// End of the latest non-empty volatile result not yet covered by a final.
    private(set) var pendingEnd: Double?

    var finalText: String { Self.join(finals.map(\.text)) }
    var display: String { Self.join(finals.map(\.text) + [volatile]) }
    var hasUnfinalizedSpeech: Bool { pendingEnd != nil }

    mutating func apply(_ segment: LiveSpeechSegment) -> Outcome {
        let before = display
        let text = Self.clean(segment.text)
        if segment.isFinal {
            let start = segment.start.isFinite ? segment.start : (finals.last.map { $0.start.nextUp } ?? 0)
            if let index = finals.firstIndex(where: { $0.start == start }) {
                finals[index].text = text
            } else {
                let index = finals.firstIndex(where: { $0.start > start }) ?? finals.endIndex
                finals.insert((start, text), at: index)
            }
            volatile = ""
            if let pending = pendingEnd,
               !pending.isFinite || !segment.end.isFinite || segment.end >= pending - Self.coverageTolerance {
                pendingEnd = nil
            }
        } else {
            volatile = text
            pendingEnd = text.isEmpty ? nil : segment.end
        }
        if finals.count > Self.segmentLimit || display.count > Self.characterLimit { return .overflow }
        let after = display
        return after == before ? .unchanged : .changed(after)
    }

    static func clean(_ text: String) -> String {
        let kept = text.unicodeScalars.map { CharacterSet.controlCharacters.contains($0) ? " " : Character($0) }
        return String(kept).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func join(_ parts: [String]) -> String {
        parts.filter { !$0.isEmpty }.joined(separator: " ")
    }
}

/// Audio capture plus recognition for exactly one press. LiveSpeech creates a
/// fresh pipeline per press and never reuses it after cancel().
@MainActor protocol LiveSpeechPipeline: AnyObject {
    /// Checks the model, prepares the analyzer and starts capturing. Throws
    /// LiveSpeechFailure for a known reason. Results and asynchronous failures
    /// arrive on the main actor through the two closures.
    func begin(results: @escaping @MainActor @Sendable (LiveSpeechSegment) -> Void,
               failure: @escaping @MainActor @Sendable (String) -> Void) async throws
    /// Stops capturing and ends the audio input. Synchronous and idempotent.
    func stopInput()
    /// Finalizes the utterance; returns after every result has been delivered.
    func finalize() async throws
    /// Tears everything down immediately. Idempotent; safe at any point.
    func cancel()
}

struct LiveSpeechEnvironment {
    /// nil when the microphone may be used, otherwise a LiveSpeechReason code.
    /// Called only from start(_:).
    var microphoneAccess: @MainActor () async -> String?
    var makePipeline: @MainActor () -> LiveSpeechPipeline
    var prepareTimeout: Duration = .seconds(15)
    var recordingLimit: Duration = .seconds(60)
    var finalizeTimeout: Duration = .seconds(8)

    static var live: LiveSpeechEnvironment {
        LiveSpeechEnvironment(microphoneAccess: { await LiveSpeech.liveMicrophoneAccess() },
                              makePipeline: { NativeLiveSpeechPipeline(source: LiveSpeechMicrophone()) })
    }
}

@MainActor final class LiveSpeech {
    private enum Phase { case preparing, listening, finishing }

    private final class Press {
        let receive: (LiveSpeechEvent) -> Void
        var phase = Phase.preparing
        var pipeline: LiveSpeechPipeline?
        var transcript = LiveSpeechTranscript()
        var work: Task<Void, Never>?
        var watchdog: Task<Void, Never>?
        init(_ receive: @escaping (LiveSpeechEvent) -> Void) { self.receive = receive }
    }

    private let environment: LiveSpeechEnvironment
    private var press: Press?

    init() { environment = .live }
    init(environment: LiveSpeechEnvironment) { self.environment = environment }

    /// True from start(_:) until the terminal event or cancel().
    var isActive: Bool { press != nil }

    /// Begins a press. An unfinished earlier press is cancelled silently first.
    func start(_ receive: @escaping (LiveSpeechEvent) -> Void) {
        cancel()
        let current = Press(receive)
        press = current
        arm(current, .preparing, after: environment.prepareTimeout, reason: LiveSpeechReason.timeout)
        current.receive(.preparing)
        guard press === current else { return }
        current.work = Task { [weak self] in await self?.prepare(current) }
    }

    /// Key released: stop recording, then deliver one .final or .unavailable.
    func finish() {
        guard let current = press else { return }
        switch current.phase {
        case .finishing:
            return
        case .preparing:
            fail(current, LiveSpeechReason.releasedEarly)
        case .listening:
            guard let pipeline = current.pipeline else { return fail(current, LiveSpeechReason.analyzerFailed) }
            // Privacy: capture stops and the input is sealed right here, before
            // any suspension. Only audio captured before release is finalized.
            // No more previews from here; results keep accumulating for the final.
            current.phase = .finishing
            pipeline.stopInput()
            arm(current, .finishing, after: environment.finalizeTimeout, reason: LiveSpeechReason.timeout)
            current.work = Task { [weak self] in
                do { try await pipeline.finalize() } catch {
                    self?.fail(current, LiveSpeechReason.analyzerFailed)
                    return
                }
                self?.complete(current)
            }
        }
    }

    /// Ends the press immediately. No further event reaches its receiver.
    func cancel() {
        guard let current = press else { return }
        press = nil
        tearDown(current)
    }

    private func prepare(_ current: Press) async {
        if let reason = await environment.microphoneAccess() { return fail(current, reason) }
        guard press === current else { return }
        let pipeline = environment.makePipeline()
        current.pipeline = pipeline
        do {
            try await pipeline.begin(results: { [weak self] in self?.accept($0, current) },
                                     failure: { [weak self] in self?.fail(current, $0) })
        } catch {
            return fail(current, (error as? LiveSpeechFailure)?.reason ?? LiveSpeechReason.analyzerFailed)
        }
        guard press === current, current.phase == .preparing else { return }
        current.phase = .listening
        arm(current, .listening, after: environment.recordingLimit, reason: LiveSpeechReason.tooLong)
        current.receive(.listening)
        // Results that arrived while preparing are shown now.
        if press === current, current.phase == .listening, !current.transcript.display.isEmpty {
            current.receive(.partial(current.transcript.display))
        }
    }

    private func accept(_ segment: LiveSpeechSegment, _ current: Press) {
        guard press === current else { return }
        switch current.transcript.apply(segment) {
        case .overflow:
            fail(current, LiveSpeechReason.overflow)
        case .changed(let display) where current.phase == .listening && !display.isEmpty:
            current.receive(.partial(display))
        default:
            break
        }
    }

    private func complete(_ current: Press) {
        guard press === current, current.phase == .finishing else { return }
        let transcript = current.transcript
        press = nil
        tearDown(current)
        if transcript.hasUnfinalizedSpeech {
            current.receive(.unavailable(LiveSpeechReason.unfinalizedSpeech))
        } else if transcript.finalText.isEmpty {
            current.receive(.unavailable(LiveSpeechReason.noSpeech))
        } else {
            current.receive(.final(transcript.finalText))
        }
    }

    private func fail(_ current: Press, _ reason: String) {
        guard press === current else { return }
        press = nil
        tearDown(current)
        current.receive(.unavailable(reason))
    }

    private func arm(_ current: Press, _ phase: Phase, after limit: Duration, reason: String) {
        current.watchdog?.cancel()
        current.watchdog = Task { [weak self] in
            try? await Task.sleep(for: limit)
            guard !Task.isCancelled, current.phase == phase else { return }
            self?.fail(current, reason)
        }
    }

    private func tearDown(_ current: Press) {
        current.watchdog?.cancel()
        current.work?.cancel()
        current.pipeline?.cancel()
        current.watchdog = nil
        current.work = nil
        current.pipeline = nil
    }

    /// Asks for the microphone only when needed; never for speech recognition.
    static func liveMicrophoneAccess() async -> String? {
        // Without a usage description macOS terminates the app on request.
        guard Bundle.main.object(forInfoDictionaryKey: "NSMicrophoneUsageDescription") is String else {
            return LiveSpeechReason.microphoneUsageMissing
        }
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: return nil
        case .restricted: return LiveSpeechReason.microphoneRestricted
        case .notDetermined:
            return await AVCaptureDevice.requestAccess(for: .audio) ? nil : LiveSpeechReason.microphoneDenied
        case .denied: return LiveSpeechReason.microphoneDenied
        @unknown default: return LiveSpeechReason.microphoneDenied
        }
    }
}

// MARK: - Audio

/// Where a pipeline's audio comes from: the microphone in the app, synthetic
/// PCM in a test harness. Buffers may be delivered on any thread; each
/// delivered buffer is handed over and must not be reused by the source.
@MainActor protocol LiveSpeechAudioSource: AnyObject {
    func inputFormat() throws -> AVAudioFormat
    func start(deliver: @escaping @Sendable (AVAudioPCMBuffer) -> Void,
               interrupted: @escaping @MainActor @Sendable () -> Void) throws
    /// Stops delivery synchronously; no buffer is delivered after it returns
    /// except one already in flight. Idempotent.
    func stop()
}

@MainActor final class LiveSpeechMicrophone: LiveSpeechAudioSource {
    private let engine = AVAudioEngine()
    private var tapped = false
    private var observer: NSObjectProtocol?

    func inputFormat() throws -> AVAudioFormat {
        let format = engine.inputNode.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            throw LiveSpeechFailure(LiveSpeechReason.microphoneUnavailable)
        }
        return format
    }

    func start(deliver: @escaping @Sendable (AVAudioPCMBuffer) -> Void,
               interrupted: @escaping @MainActor @Sendable () -> Void) throws {
        let format = try inputFormat()
        do {
            try engine.inputNode.installAudioTap(onBus: 0, bufferSize: 2048, format: format,
                                                 tapProvider: Self.tap(deliver))
        } catch {
            throw LiveSpeechFailure(LiveSpeechReason.microphoneUnavailable)
        }
        tapped = true
        observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange,
                                                          object: engine, queue: .main) { _ in
            MainActor.assumeIsolated { interrupted() }
        }
        engine.prepare()
        do { try engine.start() } catch {
            stop()
            throw LiveSpeechFailure(LiveSpeechReason.microphoneUnavailable)
        }
    }

    func stop() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        if tapped { engine.inputNode.removeTap(onBus: 0) }
        tapped = false
        engine.stop()
    }

    // Built outside the main actor: the tap runs on the audio thread. The
    // engine's read-only buffer is not relied on beyond this call: it is
    // copied once into a buffer the sink owns (AVAudioConverter needs an
    // AVAudioPCMBuffer), without unsafe no-copy wrapping.
    private nonisolated static func tap(_ deliver: @escaping @Sendable (AVAudioPCMBuffer) -> Void)
        -> @Sendable (AVReadOnlyAudioPCMBuffer, AVAudioTime) -> Void {
        { buffer, _ in
            guard buffer.frameLength > 0 else { return }
            deliver(AVAudioPCMBuffer(copying: buffer))
        }
    }
}

/// Converts captured buffers to the analyzer format and queues them. Once
/// closed (stop, cancel or overflow) it drops every later buffer. consume
/// takes ownership of the buffer it is given.
final class LiveSpeechAudioSink: @unchecked Sendable {
    static let queueLimit = 256

    private let lock = NSLock()
    private let source: AVAudioFormat
    /// nil when the source already is the analyzer format: buffers pass through.
    private let converter: AVAudioConverter?
    private let target: AVAudioFormat
    private let continuation: AsyncStream<AnalyzerInput>.Continuation
    private let failure: @Sendable (String) -> Void
    private var closed = false

    init?(from source: AVAudioFormat, to target: AVAudioFormat,
          continuation: AsyncStream<AnalyzerInput>.Continuation,
          failure: @escaping @Sendable (String) -> Void) {
        // AnalyzerInput(buffer:) traps on anything but 16-bit signed samples.
        guard target.commonFormat == .pcmFormatInt16 else { return nil }
        if source == target {
            converter = nil
        } else {
            guard let converter = AVAudioConverter(from: source, to: target) else { return nil }
            self.converter = converter
        }
        self.source = source
        self.target = target
        self.continuation = continuation
        self.failure = failure
    }

    var isClosed: Bool { lock.withLock { closed } }
    var convertsAudio: Bool { converter != nil }

    func consume(_ buffer: AVAudioPCMBuffer) {
        let reason: String? = lock.withLock {
            guard !closed else { return nil }
            // A device change can alter the format mid-press: fail closed.
            guard buffer.format == source else { return shut(LiveSpeechReason.microphoneUnavailable) }
            let ready = converter.map { Self.convert(buffer, with: $0, to: target) } ?? buffer
            guard let converted = ready else {
                return shut(LiveSpeechReason.microphoneUnavailable)
            }
            guard converted.frameLength > 0 else { return nil }
            switch continuation.yield(AnalyzerInput(buffer: converted)) {
            case .enqueued: return nil
            case .dropped: return shut(LiveSpeechReason.overflow)
            case .terminated: closed = true; return nil
            @unknown default: return shut(LiveSpeechReason.overflow)
            }
        }
        if let reason { failure(reason) }
    }

    /// Ends the input stream normally. Idempotent.
    func close() { lock.withLock { if !closed { closed = true; continuation.finish() } } }

    private func shut(_ reason: String) -> String {
        closed = true
        continuation.finish()
        return reason
    }

    /// One captured buffer in the converter's source format to the target
    /// format. The converter keeps resampler state between calls, so it is
    /// never told the input ended. nil on a conversion error.
    static func convert(_ buffer: AVAudioPCMBuffer, with converter: AVAudioConverter,
                        to target: AVAudioFormat) -> AVAudioPCMBuffer? {
        guard buffer.frameLength > 0, buffer.format.sampleRate > 0 else { return nil }
        let ratio = target.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount((Double(buffer.frameLength) * ratio).rounded(.up)) + 64
        guard let output = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else { return nil }
        var supplied = false
        var error: NSError?
        let status = converter.convert(to: output, error: &error) { _, inputStatus in
            if supplied { inputStatus.pointee = .noDataNow; return nil }
            supplied = true
            inputStatus.pointee = .haveData
            return buffer
        }
        guard status != .error, error == nil else { return nil }
        return output
    }
}

// MARK: - Recognition

@MainActor final class NativeLiveSpeechPipeline: LiveSpeechPipeline {
    private let source: LiveSpeechAudioSource
    private var analyzer: SpeechAnalyzer?
    private var sink: LiveSpeechAudioSink?
    private var results: Task<Bool, Never>?
    private var cancelled = false

    init(source: LiveSpeechAudioSource) { self.source = source }

    func begin(results deliver: @escaping @MainActor @Sendable (LiveSpeechSegment) -> Void,
               failure: @escaping @MainActor @Sendable (String) -> Void) async throws {
        let locale = try await Self.installedKoreanLocale()
        try ensureLive()
        let transcriber = DictationTranscriber(locale: locale, preset: .progressiveShortDictation)
        let natural = try source.inputFormat()
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber],
                                                                         considering: natural) else {
            throw LiveSpeechFailure(LiveSpeechReason.modelUnavailable)
        }
        try ensureLive()
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        self.analyzer = analyzer
        do { try await analyzer.prepareToAnalyze(in: format) } catch {
            try ensureLive()
            throw LiveSpeechFailure(LiveSpeechReason.analyzerFailed)
        }
        try ensureLive()
        let (stream, continuation) = AsyncStream<AnalyzerInput>.makeStream(
            bufferingPolicy: .bufferingOldest(LiveSpeechAudioSink.queueLimit))
        guard let sink = LiveSpeechAudioSink(from: natural, to: format, continuation: continuation,
                                             failure: Self.relay(failure)) else {
            continuation.finish()
            throw LiveSpeechFailure(LiveSpeechReason.microphoneUnavailable)
        }
        self.sink = sink
        self.results = Task { [weak self] in
            do {
                for try await result in transcriber.results {
                    deliver(LiveSpeechSegment(start: result.range.start.seconds, end: result.range.end.seconds,
                                              isFinal: result.isFinal, text: String(result.text.characters)))
                }
                return true
            } catch {
                if self?.cancelled == false { failure(LiveSpeechReason.analyzerFailed) }
                return false
            }
        }
        do { try await analyzer.start(inputSequence: stream) } catch {
            try ensureLive()
            throw LiveSpeechFailure(LiveSpeechReason.analyzerFailed)
        }
        try ensureLive()
        try source.start(deliver: { sink.consume($0) },
                         interrupted: { failure(LiveSpeechReason.audioInterrupted) })
    }

    func stopInput() {
        source.stop()
        sink?.close()
    }

    func finalize() async throws {
        guard !cancelled, let analyzer, let results else { throw LiveSpeechFailure(LiveSpeechReason.analyzerFailed) }
        try await analyzer.finalizeAndFinishThroughEndOfInput()
        guard await results.value, !cancelled else { throw LiveSpeechFailure(LiveSpeechReason.analyzerFailed) }
    }

    func cancel() {
        cancelled = true
        tearDown()
    }

    /// After every suspension: a cancelled pipeline releases whatever it
    /// created meanwhile and stops.
    private func ensureLive() throws {
        guard cancelled else { return }
        tearDown()
        throw CancellationError()
    }

    private func tearDown() {
        source.stop()
        sink?.close()
        sink = nil
        results?.cancel()
        results = nil
        if let analyzer {
            self.analyzer = nil
            Task { await analyzer.cancelAndFinishNow() }
        }
    }

    private nonisolated static func relay(_ failure: @escaping @MainActor @Sendable (String) -> Void) -> @Sendable (String) -> Void {
        { reason in Task { @MainActor in failure(reason) } }
    }

    /// The installed ko-KR dictation locale, or model_unavailable. Never
    /// downloads, installs or reserves assets.
    static func installedKoreanLocale() async throws -> Locale {
        let selected = await DictationTranscriber.supportedLocale(equivalentTo: Locale(identifier: "ko-KR"))
        guard let locale = matchInstalledKorean(selected, installed: await DictationTranscriber.installedLocales) else {
            throw LiveSpeechFailure(LiveSpeechReason.modelUnavailable)
        }
        return locale
    }

    nonisolated static func matchInstalledKorean(_ selected: Locale?, installed: [Locale]) -> Locale? {
        guard let selected, selected.language.languageCode == .korean else { return nil }
        let key = selected.identifier(.bcp47)
        return installed.contains { $0.identifier(.bcp47) == key } ? selected : nil
    }
}
