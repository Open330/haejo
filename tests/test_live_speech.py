"""Compile setup/LiveSpeech.swift and exercise it headlessly.

No microphone, no permission request and no speech model: the lifecycle
fixture injects a fake pipeline and fake permission; audio checks use
synthetic PCM buffers.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'setup/LiveSpeech.swift'
FIXTURES = ROOT / 'tests/fixtures'
TARGET = None


def swift_target():
    global TARGET
    if TARGET is None:
        text = (ROOT / 'signing.sh').read_text()
        version = re.search(r'^HAEJO_MACOS_TARGET=([0-9.]+)$', text, re.M).group(1)
        arch = subprocess.run(['/usr/bin/uname', '-m'], capture_output=True, text=True).stdout.strip()
        TARGET = f'{arch}-apple-macos{version}'
    return TARGET


def compile_swift(folder, files, output, mode, *extra):
    command = ['swiftc', '-swift-version', mode, *extra, '-target', swift_target(), *files, '-o', str(output)]
    return subprocess.run(command, cwd=folder, capture_output=True, text=True, timeout=300)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'swiftc on macOS required')
class LiveSpeechNativeTests(unittest.TestCase):
    def build(self, folder, fixture, mode, *extra):
        shutil.copy(SOURCE, folder / 'LiveSpeech.swift')
        shutil.copy(FIXTURES / fixture, folder / 'main.swift')
        built = compile_swift(folder, ['LiveSpeech.swift', 'main.swift'], folder / 'check', mode, *extra)
        self.assertEqual(0, built.returncode, built.stderr)
        # No warnings at all, including deprecations and concurrency checks.
        self.assertNotIn('warning:', built.stderr)

    def build_and_run(self, mode, *extra):
        with tempfile.TemporaryDirectory(prefix='live-speech-') as folder:
            folder = Path(folder)
            self.build(folder, 'live_speech_lifecycle.swift', mode, *extra)
            result = subprocess.run([str(folder / 'check')], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn('live-speech-lifecycle-pass', result.stdout)

    def test_lifecycle_swift6(self):
        self.build_and_run('6')

    def test_lifecycle_swift5(self):
        self.build_and_run('5')

    def test_lifecycle_swift5_strict_concurrency(self):
        self.build_and_run('5', '-strict-concurrency=complete')

    def test_synthetic_harness_compiles(self):
        for mode in ('5', '6'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='live-speech-harness-') as folder:
                self.build(Path(folder), 'live_speech_synthetic.swift', mode)


class LiveSpeechSourcePolicyTests(unittest.TestCase):
    """Guards for what the production file must never do."""

    def setUp(self):
        # Comments may name forbidden things to explain why they are absent.
        self.code = '\n'.join(line.split('//', 1)[0] for line in SOURCE.read_text().splitlines())

    def test_local_only_no_install_no_cloud(self):
        for forbidden in ('SFSpeechRecognizer', 'AssetInventory', 'assetInstallationRequest', 'reserve(',
                          'downloadIfNeeded', 'URLSession', 'requiresOnDeviceRecognition'):
            self.assertNotIn(forbidden, self.code)

    def test_no_raw_logging(self):
        for forbidden in ('print(', 'NSLog', 'os_log', 'Logger(', 'debugPrint', 'FileHandle', 'AVAudioFile', 'write('):
            self.assertNotIn(forbidden, self.code)

    def test_permission_requested_only_in_microphone_access(self):
        self.assertEqual(1, self.code.count('requestAccess('))
        self.assertNotIn('requestAuthorization', self.code)
        self.assertNotIn('requestRecordPermission', self.code)
        body = self.code.split('static func liveMicrophoneAccess', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('requestAccess(for: .audio)', body)
        self.assertIn('NSMicrophoneUsageDescription', body)

    def test_native_tap_api(self):
        self.assertNotIn('installTap(', self.code)          # deprecated in macOS 27
        self.assertNotIn('AVAudioNodeTapBlock', self.code)
        self.assertEqual(1, self.code.count('installAudioTap(onBus: 0'))
        self.assertIn('AVAudioPCMBuffer(copying: buffer)', self.code)
        for unsafe in ('unsafeRetaining', 'bufferListNoCopy', 'withUnsafeAudioBufferList', 'UnsafeMutablePointer'):
            self.assertNotIn(unsafe, self.code)
        stop = self.code.split('    func stop() {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('if tapped { engine.inputNode.removeTap(onBus: 0) }', stop)

    def test_release_stops_capture_synchronously(self):
        # Privacy: no capture after release, no tail, no delay before sealing input.
        for forbidden in ('releaseTail', 'tail'):
            self.assertNotIn(forbidden, self.code)
        finish = self.code.split('    func finish() {', 1)[1].split('\n    }\n', 1)[0]
        listening = finish.split('case .listening:', 1)[1]
        self.assertIn('pipeline.stopInput()', listening)
        before_stop = listening.split('pipeline.stopInput()', 1)[0]
        for suspension in ('Task', 'await', 'sleep', 'DispatchQueue', 'asyncAfter'):
            self.assertNotIn(suspension, before_stop)
        self.assertNotIn('stopInput', listening.split('Task', 1)[1])
        stop_input = self.code.split('    func stopInput() {', 1)[1].split('\n    }\n', 1)[0]
        self.assertEqual(['source.stop()', 'sink?.close()'], [l.strip() for l in stop_input.strip().splitlines()])

    def test_korean_dictation_preset(self):
        self.assertIn('DictationTranscriber(locale: locale, preset: .progressiveShortDictation)', self.code)
        self.assertIn('DictationTranscriber.installedLocales', self.code)
        self.assertIn('Locale(identifier: "ko-KR")', self.code)

    def test_public_surface(self):
        for signature in ('@MainActor final class LiveSpeech {', 'init() {',
                          'func start(_ receive: @escaping (LiveSpeechEvent) -> Void)',
                          'func finish()', 'func cancel()',
                          'case preparing', 'case listening', 'case partial(String)',
                          'case final(String)', 'case unavailable(String)'):
            self.assertIn(signature, self.code)


class LiveSpeechFirstUseTests(unittest.TestCase):
    """First use and recovery: bounded stages and a distinct Korean status per reason."""

    def setUp(self):
        self.code = '\n'.join(line.split('//', 1)[0] for line in SOURCE.read_text().splitlines())
        self.reasons = dict(re.findall(r'static let (\w+) = "([a-z_]+)"', self.code))
        controller = (ROOT / 'setup/LiveController.swift').read_text()
        body = controller.split('static func speechText(_ reason: String) -> String {', 1)[1].split('\n    }\n', 1)[0]
        self.texts = {}
        for codes, text in re.findall(r'case ((?:"[a-z_]+"(?:,\s*)?)+):\s*return "([^"]+)"', body):
            for code in re.findall(r'"([a-z_]+)"', codes):
                self.texts[code] = text
        self.default = re.search(r'default: return "([^"]+)"', body).group(1)

    def test_every_reason_has_its_own_status(self):
        for code in self.reasons.values():
            self.assertIn(code, self.texts, code)
        distinct = ['microphone_denied', 'microphone_restricted', 'microphone_usage_description_missing',
                    'released_early', 'released_during_permission', 'permission_timeout', 'prepare_timeout',
                    'timeout', 'too_long', 'no_speech', 'no_audio_input', 'silent_input',
                    'microphone_unavailable', 'model_unavailable']
        texts = [self.texts[code] for code in distinct]
        self.assertEqual(len(texts), len(set(texts)), 'each first-use case reads differently')
        self.assertNotIn(self.default, texts)

    def test_setup_waits_are_not_called_long_speech(self):
        for code in ('prepare_timeout', 'permission_timeout', 'released_during_permission', 'released_early'):
            for misleading in ('길어', '너무 오래 눌러', '말소리'):
                self.assertNotIn(misleading, self.texts[code], code)
        self.assertIn('허용', self.texts['released_during_permission'])
        self.assertIn('다시 누른 채로', self.texts['released_during_permission'])
        self.assertIn('시스템 설정', self.texts['microphone_denied'])
        self.assertNotIn('시스템 설정', self.texts['microphone_restricted'])
        self.assertIn('입력창', self.texts['microphone_restricted'])

    def test_input_statuses_never_claim_speech_was_heard(self):
        for code in ('no_audio_input', 'silent_input'):
            self.assertIn('마이크', self.texts[code])
        self.assertNotIn('마이크', self.texts['no_speech'])

    def test_every_stage_is_bounded(self):
        for bound in ('permissionTimeout', 'prepareTimeout', 'recordingLimit', 'finalizeTimeout'):
            self.assertRegex(self.code, rf'var {bound}: Duration = \.seconds\(\d+\)')
        start = self.code.split('    func start(_ receive:', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('LiveSpeechReason.permissionTimeout', start)
        self.assertIn('LiveSpeechReason.prepareTimeout', start)
        prepare = self.code.split('    private func prepare(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('LiveSpeechReason.prepareTimeout', prepare)
        self.assertIn('LiveSpeechReason.tooLong', prepare)
        self.assertNotIn('LiveSpeechReason.timeout', start + prepare)

    def test_prompt_check_only_reads_status(self):
        body = self.code.split('static func liveMicrophoneWillPrompt', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('authorizationStatus(for: .audio) == .notDetermined', body)
        self.assertNotIn('requestAccess', body)
        self.assertIn('NSMicrophoneUsageDescription', body)
        # Nothing opens Settings or restarts listening on its own.
        for forbidden in ('x-apple.systempreferences', 'NSWorkspace', 'openURL', 'open(URL'):
            self.assertNotIn(forbidden, self.code)

    def test_input_level_keeps_no_audio(self):
        sink = self.code.split('final class LiveSpeechAudioSink', 1)[1].split('\n}\n', 1)[0]
        stored = re.findall(r'private var (\w+)', sink)
        self.assertEqual(['closed', 'frames', 'heardSignal'], stored)


if __name__ == '__main__':
    unittest.main()
