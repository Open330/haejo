"""Haejo Live packaging: build-time opt-in, sources, flag, entitlement, purpose.

Headless only. codesign is never invoked; signing calls are recorded by mocks
and signatures are read back from temporary fixtures.
"""
try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load(ROOT/'setup/build_standalone_preview.py', 'live_packaging_standalone')
AUDIO = {'com.apple.security.device.audio-input': True}
AGENT = ('setup/LiveAgentSession.swift', 'setup/LiveTend.swift', 'setup/LiveTendMailbox.swift',
         'setup/LiveAgentDefaults.swift', 'setup/LiveAgentIntent.swift', 'setup/LiveAgentController.swift')
LIVE = ('setup/LiveSpeech.swift', 'setup/LiveOverlay.swift', 'setup/LiveChannel.swift', 'setup/LiveController.swift', *AGENT)


def bundle_version(version):
    """A project version as its three-part bundle version: 1.0.9rc3 -> 1.0.9."""
    match = re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:(?:a|b|rc)(?:0|[1-9][0-9]*))?', version)
    if not match:
        raise AssertionError(f'unsupported project version {version!r}')
    return '.'.join(match.groups())


def project_bundle_version():
    """This checkout's expected bundle version, read from pyproject.toml."""
    with (ROOT/'pyproject.toml').open('rb') as stream:
        return bundle_version(tomllib.load(stream)['project']['version'])


BUNDLE_VERSION = project_bundle_version()
INVALID = ('', 'true', 'yes', 'on', '2', ' 1', '1 ', '01', 'TRUE', 'enabled')


def entitlement_output(value):
    """What `codesign -d --entitlements - --xml` prints: a blob header then XML, or nothing."""
    if value is None:
        return subprocess.CompletedProcess([], 0, b'', b'Executable=/x\n')
    return subprocess.CompletedProcess([], 0, b'\xfa\xde\x71\x71\x00\x00\x01\x00' + plistlib.dumps(value), b'')


def signature_reader(entitlements):
    """Map a signed path's name to the entitlements its fixture signature holds."""
    def run(argv, **kwargs):
        if argv[:2] != ['codesign', '-d'] or '--entitlements' not in argv:
            raise AssertionError(f'unexpected command {argv[:2]}')
        return entitlement_output(entitlements.get(Path(argv[-1]).name))
    return run


def app_fixture(folder, info=None, helper_info=None):
    app = Path(folder)/'Haejo.app'
    (app/'Contents/MacOS').mkdir(parents=True)
    helper = app/'Contents/Resources/runtime/helper/Haejo Helper.app'
    (helper/'Contents/MacOS').mkdir(parents=True)
    (app/'Contents/Resources/runtime/launcher').mkdir(parents=True)
    (app/'Contents/Info.plist').write_bytes(plistlib.dumps(
        info if info is not None else {'CFBundleIdentifier': 'open330.haejo.app',
                                       'NSMicrophoneUsageDescription': builder.MICROPHONE_PURPOSE}))
    (helper/'Contents/Info.plist').write_bytes(plistlib.dumps(
        helper_info if helper_info is not None else {'CFBundleIdentifier': 'open330.haejo.helper'}))
    return app


ENABLED = {'Haejo.app': AUDIO, 'HaejoSetup': AUDIO, 'haejo': None,
           'Haejo Helper.app': None, 'HaejoHelper': None}
DISABLED = dict.fromkeys(ENABLED)
OFF_INFO = {'CFBundleIdentifier': 'open330.haejo.app'}


def run_cli(script, environ, *arguments):
    """Run a build script only as far as its argument/switch checks."""
    env = {key: value for key, value in os.environ.items() if key != 'HAEJO_ENABLE_LIVE'}
    env.update(environ)
    return subprocess.run([sys.executable, '-B', str(ROOT/'setup'/script), *arguments],
                          env=env, capture_output=True, text=True, timeout=60, cwd=ROOT)


class ProjectVersionTests(unittest.TestCase):
    def test_expected_bundle_version_comes_from_pyproject(self):
        self.assertEqual('1.0.9', bundle_version('1.0.9rc3'))
        self.assertEqual('1.0.8', bundle_version('1.0.8'))
        self.assertEqual('2.10.0', bundle_version('2.10.0b1'))
        for version in ('1.0', '1.0.9.1', '01.0.9', '1.0.9-rc3', '1.0.9rc', '1.0.9rc03', '1.0.9.dev1',
                        '1.0.9+local', ' 1.0.9', 'v1.0.9', ''):
            with self.assertRaises(AssertionError):
                bundle_version(version)
        self.assertRegex(BUNDLE_VERSION, r'^[0-9]+\.[0-9]+\.[0-9]+$')


class LiveSwitchTests(unittest.TestCase):
    def test_switch_is_off_unless_exactly_one(self):
        self.assertFalse(builder.live_mode({}))
        self.assertFalse(builder.live_mode({'HAEJO_ENABLE_LIVE': '0'}))
        self.assertTrue(builder.live_mode({'HAEJO_ENABLE_LIVE': '1'}))
        for value in INVALID:
            with self.assertRaisesRegex(ValueError, 'unset, 0 or 1'):
                builder.live_mode({'HAEJO_ENABLE_LIVE': value})

    def test_mode_must_be_a_bool_not_an_environment_string(self):
        for value in ('1', 1, None, 'true'):
            for call in (builder.setup_source_paths, builder.setup_swift_flags):
                with self.assertRaises(TypeError):
                    call(value)
            with tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(TypeError):
                    builder.compile_setup(Path(folder)/'HaejoSetup', Path(folder), value)
                with self.assertRaises(TypeError):
                    builder.build(Path(folder)/'Haejo.app', 'unused', value)
                self.assertEqual([], list(Path(folder).iterdir()))

    def test_invalid_switch_stops_every_cli_before_report_or_output(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder)/'report.json'; output = Path(folder)/'Haejo.app'
            for value in ('yes', '2'):
                standalone = run_cli('build_standalone_preview.py', {'HAEJO_ENABLE_LIVE': value},
                                     '--output', str(output), '--identity', 'unused', '--report', str(report))
                preview = run_cli('build_preview.py', {'HAEJO_ENABLE_LIVE': value}, '--output', str(output))
                for result in (standalone, preview):
                    self.assertEqual(2, result.returncode, result.stderr)
                    self.assertIn('HAEJO_ENABLE_LIVE must be unset, 0 or 1', result.stderr)
            self.assertEqual([], list(Path(folder).iterdir()))


class SourceManifestTests(unittest.TestCase):
    def test_disabled_build_compiles_no_live_source_or_flag(self):
        paths = builder.setup_source_paths(False)
        self.assertEqual(['setup/main.swift', 'setup/PermissionState.swift', 'setup/ActivityCenter.swift',
                          'setup/ApprovalCenter.swift', 'RuntimeStatus.swift'], paths)
        self.assertFalse(any('Live' in path for path in paths))
        self.assertEqual([], builder.setup_swift_flags(False))

    def test_enabled_build_adds_every_live_source_signing_policy_and_flag(self):
        paths = builder.setup_source_paths(True)
        self.assertEqual(len(paths), len(set(paths)))
        self.assertEqual(builder.setup_source_paths(False), [p for p in paths if p not in (*LIVE, 'SigningPolicy.swift')])
        for name in (*LIVE, 'SigningPolicy.swift'):
            self.assertIn(name, paths)
        self.assertEqual(['-D', 'HAEJO_LIVE'], builder.setup_swift_flags(True))

    def test_agent_panel_sources_ride_on_the_live_opt_in_only(self):
        enabled = builder.setup_source_paths(True)
        for name in AGENT:
            self.assertIn(name, enabled)
            self.assertNotIn(name, builder.setup_source_paths(False))
        self.assertFalse(any('Agent' in p or 'Tend' in p for p in builder.setup_source_paths(False)))

    def test_agent_defaults_and_intent_compile_before_the_agent_panel(self):
        enabled = builder.setup_source_paths(True)
        controller = enabled.index('setup/LiveAgentController.swift')
        for name in ('setup/LiveAgentDefaults.swift', 'setup/LiveAgentIntent.swift'):
            self.assertEqual(1, enabled.count(name))
            self.assertLess(enabled.index(name), controller)
            self.assertNotIn(name, builder.setup_source_paths(False))

    def compile_with_fake_root(self, *mode):
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder)/'repo'
            for name in builder.setup_source_paths(True):
                (fake/name).parent.mkdir(parents=True, exist_ok=True)
                (fake/name).write_text('// ' + name)
            (fake/'signing.sh').write_text('HAEJO_MACOS_TARGET=27.0\n')
            work = Path(folder)/'work'; work.mkdir()
            with patch.object(builder, 'ROOT', fake), patch.object(builder, 'run', lambda argv, **kw: calls.append(argv)):
                builder.compile_setup(work/'HaejoSetup', work, *mode)
            copied = sorted(p.name for p in (work/'setup-source').iterdir())
        argv, = calls
        self.assertIn('-macos27.0', argv[argv.index('-target')+1])
        for name in copied:
            self.assertIn(name, argv)  # relative names keep host paths out of #filePath
        self.assertFalse(any(str(fake) in a for a in argv if a.endswith('.swift')))
        return argv, copied

    def test_compile_setup_defaults_to_disabled(self):
        for mode in ((), (False,)):
            argv, copied = self.compile_with_fake_root(*mode)
            self.assertNotIn('HAEJO_LIVE', argv)
            self.assertEqual(sorted(Path(p).name for p in builder.setup_source_paths(False)), copied)

    def test_compile_setup_enabled_passes_flag_and_live_sources(self):
        argv, copied = self.compile_with_fake_root(True)
        self.assertEqual(['-D', 'HAEJO_LIVE'], argv[argv.index('-D'):argv.index('-D')+2])
        self.assertEqual(sorted(Path(p).name for p in builder.setup_source_paths(True)), copied)

    def test_stale_source_checks_follow_the_mode(self):
        standalone = (ROOT/'setup/build_standalone_preview.py').read_text()
        self.assertIn("*setup_source_paths(live),\n            *((LIVE_ENTITLEMENTS,) if live else ())", standalone)
        distribution = (ROOT/'setup/build_distribution.py').read_text()
        # Every committed setup/ file stays pinned to the commit in either mode.
        self.assertIn("name.startswith(('haejo/','helper/','launcher/','setup/'", distribution)
        self.assertIn("'SigningPolicy.swift'", distribution)

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc')
                         and all((ROOT/name).is_file() for name in LIVE), 'Live sources and swiftc required')
    def test_actual_setup_compiles_in_both_modes_without_host_paths(self):
        for live in (False, True):
            with self.subTest(live=live), tempfile.TemporaryDirectory() as folder:
                work = Path(folder); binary = work/'HaejoSetup'
                builder.compile_setup(binary, work, live)
                data = binary.read_bytes()
                self.assertNotIn(str(Path.home()).encode(), data)
                self.assertNotIn(str(ROOT).encode(), data)
                self.assertEqual(live, b'LiveController' in data)


class AudioPolicyTests(unittest.TestCase):
    def test_checked_in_file_grants_audio_input_only(self):
        self.assertEqual(ROOT/'setup/LiveAudio.entitlements', builder.live_entitlements())
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'setup').mkdir()
            for extra in ({**AUDIO, 'com.apple.security.cs.disable-library-validation': True},
                          {'com.apple.security.device.audio-input': False}, {}):
                (Path(folder)/builder.LIVE_ENTITLEMENTS).write_bytes(plistlib.dumps(extra))
                with self.assertRaisesRegex(RuntimeError, 'audio input only'):
                    builder.live_entitlements(folder)

    def test_signed_entitlements_parse_blob_and_absence(self):
        self.assertEqual(AUDIO, builder.signed_entitlements('/x', lambda *a, **k: entitlement_output(AUDIO)))
        self.assertEqual({}, builder.signed_entitlements('/x', lambda *a, **k: entitlement_output(None)))

    def test_enabled_only_the_main_app_holds_audio_input(self):
        with tempfile.TemporaryDirectory() as folder:
            app = app_fixture(folder)
            self.assertEqual({'live_enabled': True, 'audio_input': 'main_app_only'},
                             builder.require_audio_policy(app, True, signature_reader(ENABLED)))
            for name in ('haejo', 'Haejo Helper.app', 'HaejoHelper'):
                with self.assertRaisesRegex(RuntimeError, 'must not hold audio input'):
                    builder.require_audio_policy(app, True, signature_reader({**ENABLED, name: AUDIO}))
            for name, value in (('Haejo.app', None), ('HaejoSetup', None),
                                ('HaejoSetup', {**AUDIO, 'com.apple.security.get-task-allow': True})):
                with self.assertRaisesRegex(RuntimeError, 'only entitlement'):
                    builder.require_audio_policy(app, True, signature_reader({**ENABLED, name: value}))

    def test_disabled_rejects_any_audio_entitlement_or_purpose_anywhere(self):
        with tempfile.TemporaryDirectory() as folder:
            app = app_fixture(folder, info=OFF_INFO)
            self.assertEqual({'live_enabled': False, 'audio_input': 'absent'},
                             builder.require_audio_policy(app, False, signature_reader(DISABLED)))
            for name in ('Haejo.app', 'HaejoSetup'):
                with self.assertRaisesRegex(RuntimeError, 'without Live must hold no entitlements'):
                    builder.require_audio_policy(app, False, signature_reader({**DISABLED, name: AUDIO}))
            for name in ('haejo', 'Haejo Helper.app', 'HaejoHelper'):
                with self.assertRaisesRegex(RuntimeError, 'must not hold audio input'):
                    builder.require_audio_policy(app, False, signature_reader({**DISABLED, name: AUDIO}))
            # An enabled-looking bundle never passes as disabled.
            with self.assertRaises(RuntimeError):
                builder.require_audio_policy(app, False, signature_reader(ENABLED))
        for info in ({**OFF_INFO, 'NSMicrophoneUsageDescription': builder.MICROPHONE_PURPOSE},
                     {**OFF_INFO, 'NSSpeechRecognitionUsageDescription': 'x'}):
            with tempfile.TemporaryDirectory() as folder, self.assertRaises(RuntimeError):
                builder.require_audio_policy(app_fixture(folder, info=info), False, signature_reader(DISABLED))
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(RuntimeError, 'Helper'):
            app = app_fixture(folder, info=OFF_INFO, helper_info={'NSMicrophoneUsageDescription': 'x'})
            builder.require_audio_policy(app, False, signature_reader(DISABLED))

    def test_enabled_purpose_strings_are_korean_main_app_only_and_no_speech_recognition(self):
        self.assertRegex(builder.MICROPHONE_PURPOSE, '[가-힣]')
        self.assertIn('이 Mac', builder.MICROPHONE_PURPOSE)
        cases = (OFF_INFO, {'NSMicrophoneUsageDescription': 'Microphone needed'},
                 {'NSMicrophoneUsageDescription': builder.MICROPHONE_PURPOSE, 'NSSpeechRecognitionUsageDescription': 'x'})
        for info in cases:
            with tempfile.TemporaryDirectory() as folder, self.assertRaises(RuntimeError):
                builder.require_audio_policy(app_fixture(folder, info=info), True, signature_reader(ENABLED))
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(RuntimeError, 'Helper'):
            app = app_fixture(folder, helper_info={'NSMicrophoneUsageDescription': builder.MICROPHONE_PURPOSE})
            builder.require_audio_policy(app, True, signature_reader(ENABLED))

    @unittest.skipUnless((ROOT/'setup/LiveSpeech.swift').is_file(), 'LiveSpeech.swift not present')
    def test_speech_stays_on_device_without_speech_recognition_authorization(self):
        # SpeechAnalyzer runs locally and needs no speech-recognition purpose
        # string; adding SFSpeechRecognizer (server or authorization) would.
        speech = (ROOT/'setup/LiveSpeech.swift').read_text()
        self.assertIn('SpeechAnalyzer', speech)
        self.assertNotIn('SFSpeechRecognizer', speech)
        self.assertNotIn('requestAuthorization', speech)


class StandaloneBuildTests(unittest.TestCase):
    def test_entitlement_purpose_and_check_follow_the_mode(self):
        source = (ROOT/'setup/build_standalone_preview.py').read_text()
        self.assertIn("def build(output, identity, live=False):", source)
        self.assertIn("entitlements=live_entitlements() if live else None", source)
        self.assertIn("if live:info['NSMicrophoneUsageDescription']=MICROPHONE_PURPOSE", source)
        body = source[source.index('def build(output, identity, live=False):'):source.index("if __name__=='__main__':")]
        self.assertEqual(1, body.count('MICROPHONE_PURPOSE'))  # only behind `if live:`
        self.assertEqual(1, body.count('live_entitlements('))
        self.assertIn("compile_setup(executable, Path(folder), live)", source)
        self.assertIn("report['audio_policy']=require_audio_policy(app,live)", source)
        self.assertEqual(2, source.count(',owner_requirement,entitlements)'))
        others = [line for line in source.splitlines()
                  if re.search(r"^\s+.*(?<!def )\bsign\((launcher|helper_app|path)\b", line)]
        self.assertEqual(3, len(others))  # launcher, native runtime files, helper
        for line in others:
            self.assertNotIn('entitlements', line)
        # The switch is read once, in the CLI, before the report file exists.
        main = source[source.index("if __name__=='__main__':"):]
        self.assertLess(main.index('live=live_mode()'), main.index('os.open('))
        self.assertIn('build(args.output,args.identity,live)', main)
        self.assertEqual(1, source.count('live_mode()'))
        self.assertIn(f"'CFBundleShortVersionString':'{BUNDLE_VERSION}'", source)

    def test_signing_argv_carries_entitlements_only_when_given(self):
        calls = []
        with patch.object(builder, 'run', lambda argv, **kw: calls.append(argv)):
            builder.sign(Path('/x/haejo'), 'ID', 'open330.haejo', 'req')
            builder.sign(Path('/x/HaejoSetup'), 'ID', 'open330.haejo.app', 'req', None)
            builder.sign(Path('/x/HaejoSetup'), 'ID', 'open330.haejo.app', 'req', Path('/e/LiveAudio.entitlements'))
        self.assertNotIn('--entitlements', calls[0])
        self.assertNotIn('--entitlements', calls[1])
        self.assertEqual('/e/LiveAudio.entitlements', calls[2][calls[2].index('--entitlements')+1])
        self.assertIn('runtime', calls[2])


class CheckoutPreviewTests(unittest.TestCase):
    def build_checkout_preview(self, folder, live, signed=None):
        repo = Path(folder).resolve()/'repo'
        (repo/'setup').mkdir(parents=True)
        for name in ('build_preview.py', 'build_standalone_preview.py', 'LiveAudio.entitlements'):
            shutil.copy2(ROOT/'setup'/name, repo/'setup'/name)
        for name in ('.venv/bin/python', 'launcher/haejo', 'skill/install.sh',
                     'docs/assets/haejo-app.icns', 'docs/assets/haejo-logo.svg', 'docs/assets/haejo-menu-template.svg'):
            (repo/name).parent.mkdir(parents=True, exist_ok=True); (repo/name).write_text('fixture')
        (repo/'helper/Haejo Helper.app').mkdir(parents=True)
        module = load(repo/'setup/build_preview.py', 'live_packaging_checkout_preview')
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(list(argv))
            if argv[0] == 'swiftc':
                Path(argv[argv.index('-o')+1]).write_bytes(b'binary')
            if argv[:2] == ['codesign', '-d']:
                return entitlement_output(signed)
            return subprocess.CompletedProcess(argv, 0, b'', b'')
        output = Path(folder)/'Haejo.app'
        with patch.dict('os.environ', {'HAEJO_SIGN_IDENTITY': 'Fixture'}), \
             patch('subprocess.run', fake_run), patch('subprocess.check_output', side_effect=AssertionError), \
             contextlib.redirect_stdout(io.StringIO()) as printed:
            module.build(output, live)
        return repo, output, calls, printed.getvalue()

    def check_common(self, repo, output, calls):
        signs = [c for c in calls if c[:2] == ['codesign', '--force']]
        self.assertEqual(2, len(signs))
        for argv in signs:
            self.assertNotIn('--entitlements', argv)  # the dev app never records audio
            self.assertEqual('open330.haejo.app.dev', argv[argv.index('--identifier')+1])
        info = plistlib.loads((output/'Contents/Info.plist').read_bytes())
        self.assertEqual('open330.haejo.app.dev', info['CFBundleIdentifier'])
        self.assertEqual(BUNDLE_VERSION, info['CFBundleShortVersionString'])
        self.assertNotIn('NSMicrophoneUsageDescription', info)
        self.assertNotIn('NSSpeechRecognitionUsageDescription', info)
        swift, = [c for c in calls if c[0] == 'swiftc']
        return swift

    def test_disabled_dev_preview_is_the_ordinary_menu_app(self):
        with tempfile.TemporaryDirectory() as folder:
            repo, output, calls, printed = self.build_checkout_preview(folder, False)
            swift = self.check_common(repo, output, calls)
            self.assertNotIn('HAEJO_LIVE', swift)
            self.assertFalse(any('Live' in a or 'SigningPolicy' in a for a in swift))
            self.assertNotIn('Haejo Live', printed)

    def test_enabled_dev_preview_shows_disabled_menu_without_microphone(self):
        with tempfile.TemporaryDirectory() as folder:
            repo, output, calls, printed = self.build_checkout_preview(folder, True)
            swift = self.check_common(repo, output, calls)
            self.assertEqual(['-D', 'HAEJO_LIVE'], swift[1:3])
            for name in (*LIVE, 'SigningPolicy.swift', 'RuntimeStatus.swift'):
                self.assertIn(str(repo/name), swift)
            self.assertIn('Haejo Live menu shown disabled', printed)
            self.assertIn('accepts only open330.haejo.app', printed)

    def test_dev_preview_refuses_an_accidental_audio_entitlement(self):
        for live in (False, True):
            with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(SystemExit, 'must not hold audio'):
                self.build_checkout_preview(folder, live, signed=AUDIO)
            # Refused before the signed app was moved into place.
            with tempfile.TemporaryDirectory() as folder:
                with contextlib.suppress(SystemExit):
                    self.build_checkout_preview(folder, live, signed=AUDIO)
                self.assertFalse((Path(folder)/'Haejo.app').exists())


if __name__ == '__main__':
    unittest.main()
