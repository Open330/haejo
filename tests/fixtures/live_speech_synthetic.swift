// Optional, non-production harness: feeds a synthetic/test audio file through
// the real LiveSpeech + NativeLiveSpeechPipeline code path (conversion,
// SpeechAnalyzer, DictationTranscriber, finalization) instead of the
// microphone. Never requests microphone permission. Uses only an installed
// ko-KR model; never downloads. Use test audio only, never real conversations.
//
// Build (from a temporary directory):
//   cp setup/LiveSpeech.swift tests/fixtures/live_speech_synthetic.swift "$TMP"/
//   mv "$TMP"/live_speech_synthetic.swift "$TMP"/main.swift
//   swiftc -swift-version 6 -target arm64-apple-macos27.0 "$TMP"/LiveSpeech.swift "$TMP"/main.swift -o "$TMP"/harness
// Run:
//   "$TMP"/harness test-audio.wav [--cancel-after-ms N]
// Prints one JSON object per event, then exits 0 on .final, 3 on
// .unavailable, 4 when cancelled, 2 on usage or file errors.
import AVFoundation
import Foundation

@MainActor final class SyntheticFileSource: LiveSpeechAudioSource {
    private let file: AVAudioFile
    private let onEnd: @MainActor () -> Void
    private var feeder: Task<Void, Never>?
    private let stopped = Flag()

    init(url: URL, onEnd: @escaping @MainActor @Sendable () -> Void) throws {
        file = try AVAudioFile(forReading: url)
        self.onEnd = onEnd
    }

    func inputFormat() throws -> AVAudioFormat { file.processingFormat }

    func start(deliver: @escaping @Sendable (AVAudioPCMBuffer) -> Void,
               interrupted: @escaping @MainActor @Sendable () -> Void) throws {
        let chunk = AVAudioFrameCount(file.processingFormat.sampleRate / 10)
        feeder = Task { [file, stopped, onEnd] in
            while !stopped.value, file.framePosition < file.length {
                guard let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: chunk),
                      (try? file.read(into: buffer, frameCount: chunk)) != nil, buffer.frameLength > 0 else { break }
                deliver(buffer)
                try? await Task.sleep(for: .milliseconds(100))   // real-time pacing
            }
            if !stopped.value { onEnd() }
        }
    }

    func stop() { stopped.set(); feeder?.cancel(); feeder = nil }
}

final class Flag: @unchecked Sendable {
    private let lock = NSLock(); private var raised = false
    var value: Bool { lock.withLock { raised } }
    func set() { lock.withLock { raised = true } }
}

func emit(_ fields: [String: String]) {
    let data = try! JSONSerialization.data(withJSONObject: fields, options: [.sortedKeys])
    print(String(decoding: data, as: UTF8.self)); fflush(stdout)
}

@MainActor func runHarness() {
    let arguments = Array(CommandLine.arguments.dropFirst())
    guard let path = arguments.first else {
        FileHandle.standardError.write(Data("usage: harness AUDIO_FILE [--cancel-after-ms N]\n".utf8)); exit(2)
    }
    let cancelAfter = arguments.firstIndex(of: "--cancel-after-ms").flatMap { i in
        arguments.indices.contains(i + 1) ? Int(arguments[i + 1]) : nil
    }
    let url = URL(fileURLWithPath: path)
    do { _ = try AVAudioFile(forReading: url) } catch {
        FileHandle.standardError.write(Data("cannot read audio file\n".utf8)); exit(2)
    }
    let started = ProcessInfo.processInfo.systemUptime
    func ms() -> String { String(Int((ProcessInfo.processInfo.systemUptime - started) * 1000)) }
    var speech: LiveSpeech!
    let environment = LiveSpeechEnvironment(
        microphoneAccess: { nil },   // no microphone is used
        makePipeline: {
            NativeLiveSpeechPipeline(source: try! SyntheticFileSource(url: url, onEnd: {
                emit(["event": "input_end", "ms": ms()]); speech.finish()
            }))
        })
    speech = LiveSpeech(environment: environment)
    speech.start { event in
        switch event {
        case .preparing: emit(["event": "preparing", "ms": ms()])
        case .listening: emit(["event": "listening", "ms": ms()])
        case .partial(let text): emit(["event": "partial", "ms": ms(), "text": text])
        case .final(let text): emit(["event": "final", "ms": ms(), "text": text]); exit(0)
        case .unavailable(let reason): emit(["event": "unavailable", "ms": ms(), "reason": reason]); exit(3)
        }
    }
    if let cancelAfter {
        Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(cancelAfter))
            speech.cancel(); emit(["event": "cancelled", "ms": ms()])
            try? await Task.sleep(for: .seconds(2))   // stale callbacks would print here
            exit(4)
        }
    }
}

Task { @MainActor in runHarness() }
dispatchMain()
