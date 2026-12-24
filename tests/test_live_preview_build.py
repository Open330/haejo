"""Synthetic internal Live build. No compiler, signing identity, UI or installed app."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'setup'))
import build_live_preview as live
from build_live_preview import distribution, preview

TEAM = '728FW73BS8'
TAG = 'v1.0.9-preview.10'
OLD = 'v1.0.9-preview.9'
COMMIT, TREE, BASE = ('a'*40, 'b'*40, 'c'*40)
NAMES = ('ada-url', 'cffi', 'greenlet', 'haejo-runtime', 'pycparser', 'pyobjc-core',
         'pyobjc-framework-applicationservices', 'pyobjc-framework-cocoa', 'pyobjc-framework-coremedia',
         'pyobjc-framework-coretext', 'pyobjc-framework-quartz', 'pyobjc-framework-screencapturekit')
MAIN = 'Contents/MacOS/HaejoSetup'
RUNTIME = 'Contents/Resources/runtime'
HELPER = RUNTIME+'/helper/Haejo Helper.app'
LAUNCHER = RUNTIME+'/launcher/haejo'
SITE = RUNTIME+'/.venv/lib/python3.14/site-packages'
NATIVE = [MAIN, LAUNCHER, HELPER+'/Contents/MacOS/HaejoHelper', RUNTIME+'/.venv/bin/python3.14',
          SITE+'/greenlet/_greenlet.so']
SIGNATURE = ('CodeDirectory v=20500 size=300 flags=0x10000(runtime) hashes=1+7\n'
             'TeamIdentifier='+TEAM+'\nTimestamp=Dec 20, 2026 at 12:00:00 PM\n')


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data)


def info(path, **changes):
    data = dict(CFBundleShortVersionString='1.0.9', CFBundleVersion='9', HaejoReleaseTag=OLD,
                CFBundleIdentifier=live.APP_ID)
    write(path/'Contents/Info.plist', plistlib.dumps({**data, **changes}))


class GuardTests(unittest.TestCase):
    def test_only_internal_switch_and_canonical_preview_tags(self):
        self.assertTrue(live.require_live({'HAEJO_ENABLE_LIVE': '1'}))
        with self.assertRaises(RuntimeError):
            distribution.require_no_live({'HAEJO_ENABLE_LIVE': '1'})
        for env in ({}, {'HAEJO_ENABLE_LIVE': '0'}, {'HAEJO_ENABLE_LIVE': 'true'}, {'HAEJO_ENABLE_LIVE': ' 1'}):
            with self.subTest(env=env), self.assertRaises((ValueError, RuntimeError)):
                live.require_live(env)
        self.assertEqual(('1.0.9', '10'), live.live_preview_version(TAG))
        self.assertEqual('1.0.9', live.project_version())
        for tag in ('v1.0.9', 'v1.0.9-rc.10', 'v1.0.9-preview.01', 'v1.0.9-preview.0', TAG+'\n', '../'+TAG):
            with self.assertRaises(ValueError):
                live.live_preview_version(tag)

    def test_version_must_upgrade_both_tag_and_build_and_match_the_app(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)/'previous.app'
            info(app)
            self.assertTrue(live.require_newer(live.baseline_version(app), '1.0.9', '10'))
            for tag in (TAG, 'v1.0.9-rc.1', 'v1.0.9', 'v1.0.9-preview.11'):
                info(app, HaejoReleaseTag=tag)
                with self.subTest(tag=tag), self.assertRaises(RuntimeError):
                    live.require_newer(live.baseline_version(app), '1.0.9', '10')
            info(app, CFBundleVersion='10')
            with self.assertRaisesRegex(RuntimeError, 'CFBundleVersion'):
                live.require_newer(live.baseline_version(app), '1.0.9', '10')
            for changes in ({'CFBundleVersion': 'unknown'}, {'CFBundleIdentifier': 'open330.haejo.app.dev'},
                            {'CFBundleShortVersionString': '1.0.8'}, {'HaejoReleaseTag': 'unknown'}):
                info(app, **changes)
                with self.assertRaises(RuntimeError):
                    live.baseline_version(app)

    def test_destination_and_report_must_be_private_new_and_outside_checkout_and_baseline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            out, report = root/'Haejo.app', root/'report.json'
            prior, repo = root/'previous.app', root/'source'
            for path in (repo, prior):
                path.mkdir(mode=0o700)
            link = root/'alias'
            link.symlink_to(root)
            existing = root/'existing.app'
            existing.touch()
            broken = root/'dangling'
            broken.symlink_to(root/'missing')
            with mock.patch.object(live, 'ROOT', repo):
                self.assertEqual(out, live.check_paths(out, report, prior))
                for app, log in ((out, out), (existing, report), (root/'wrong', report),
                                 (out, broken), (link/out.name, report), (out, link/report.name),
                                 (repo/out.name, report), (out, repo/report.name), (out, prior/report.name)):
                    with self.subTest(app=app, log=log), self.assertRaises((ValueError, OSError)):
                        live.check_paths(app, log, prior)
                repo.chmod(0o755)
                with self.assertRaisesRegex(ValueError, 'private'):
                    live.check_paths(repo/out.name, report, prior)

    def test_wrong_team_unsigned_untimestamped_and_unhardened_code_is_refused(self):
        for old, new, error in ((TEAM, 'AAAAAAAAAA', 'team'), ('Timestamp=', 'NoTimestamp=', 'timestamp'),
                                ('Timestamp=', 'Signed Time=', 'timestamp'), ('runtime', 'adhoc', 'runtime')):
            def read(argv, **kwargs):
                return subprocess.CompletedProcess(argv, 0, '', SIGNATURE.replace(old, new))
            with self.subTest(old=old, new=new), self.assertRaisesRegex(RuntimeError, error):
                live.require_release_signatures([Path('module.so')], TEAM, read)

    def test_provenance_rejects_bad_tree_or_unrelated_base(self):
        good = subprocess.CompletedProcess([], 0, TREE+'\n', '')
        bad = subprocess.CompletedProcess([], 1, '', '')
        with self.assertRaisesRegex(RuntimeError, 'ancestor'):
            live.source_tree(base=BASE, run=mock.Mock(side_effect=[good, bad]))
        with self.assertRaisesRegex(RuntimeError, 'tree id'):
            live.source_tree(run=mock.Mock(return_value=bad))
        with self.assertRaisesRegex(ValueError, 'full commit'):
            live.source_tree(base='HEAD', run=mock.Mock(return_value=good))


class SyntheticBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name).resolve()
        self.root = self.folder/'repo'
        self.output = self.folder/'Haejo.app'
        self.report = self.folder/'report.json'
        self.baseline = self.folder/'SOURCE-MANIFEST.json'
        self.packages = dict.fromkeys(NAMES, '1.0')
        self.previous = {'schema': 1, 'distributions': self.packages.copy(), 'native_paths': NATIVE.copy()}
        self.baseline.write_text(json.dumps({'release_tag': OLD, 'distribution_inventory': self.previous}))
        self.files = {
            'haejo/live_runtime.py': b'pass\n', 'haejo/__init__.py': b'', 'skill/SKILL.md': b'guide',
            'docs/haejo-live.md': b'live', 'docs/assets/demos/large.mp4': b'demo',
            'README.md': b'English', 'README.ko.md': b'Korean',
            'pyproject.toml': b'[project]\nversion = "1.0.9rc3"\n',
            preview.LIVE_ENTITLEMENTS: plistlib.dumps({preview.AUDIO_INPUT: True}),
        }
        source = {**self.files, 'LICENSE': b'MIT', '.python-version': b'3.14\n', 'skill/docs': b'../docs'}
        entries = []
        for name, data in source.items():
            if name == 'skill/docs':
                (self.root/name).symlink_to('../docs')
                mode = '120000'
            else:
                write(self.root/name, data)
                mode = '100644'
            oid = hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()
            entries.append(f'{mode} blob {oid}\t{name}\0'.encode())
        self.snapshot = {'schema': 1, 'workspace_commit': COMMIT, 'all_inputs_match_commit': True,
                         'files': {name: hashlib.sha256(data).hexdigest() for name, data in self.files.items()}}
        self.signatures = {}
        self.commands = []
        self.env = []
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        patch = self.stack.enter_context
        patch(mock.patch.dict(os.environ, {'HAEJO_ENABLE_LIVE': '1', 'HAEJO_ENABLE_EXPERIMENTAL_FOREGROUND': '1'}))
        for module in (live, distribution, preview):
            patch(mock.patch.object(module, 'ROOT', self.root))
        self.sources = patch(mock.patch.object(distribution, 'committed_sources', return_value=self.snapshot))
        self.environment = patch(mock.patch.object(distribution, 'require_release_environment', return_value=self.packages))
        patch(mock.patch.object(distribution, 'require_minimum_macos', return_value='27.0'))
        patch(mock.patch.object(subprocess, 'run', self.command))
        patch(mock.patch.object(subprocess, 'check_output', return_value=b''.join(entries)))
        self.standalone = patch(mock.patch.object(preview, 'build', side_effect=self.fake_standalone))

    def command(self, argv, **kwargs):
        self.commands.append(argv)
        result = subprocess.CompletedProcess(argv, 0, b'', b'')
        if argv[0] == 'git':
            self.assertIn(argv[3], ('merge-base', 'rev-parse'))
            result.stdout = TREE+'\n'
        elif argv[0] == 'bash':
            self.env.append(kwargs['env']['HAEJO_ENABLE_EXPERIMENTAL_FOREGROUND'])
        elif argv[:2] == ['codesign', '-dv']:
            result.stderr = SIGNATURE
        elif argv[:2] == ['codesign', '--force']:
            path = Path(argv[-1])
            if '--entitlements' in argv:
                self.signatures[path] = Path(argv[argv.index('--entitlements')+1]).read_bytes()
            if path == self.output:
                self.assertTrue((path/'Contents/Resources/first-run-source.json').is_file())
        elif argv[:2] == ['codesign', '-d']:
            result.stdout = self.signatures.get(Path(argv[-1]), b'')
        else:
            self.assertEqual(['codesign', '--verify'], argv[:2])
            self.assertIn('--strict', argv)
        return result

    def fake_standalone(self, app, identity, live):
        self.assertIs(live, True)
        info(app, NSMicrophoneUsageDescription=preview.MICROPHONE_PURPOSE)
        write(app/HELPER/'Contents/Info.plist', plistlib.dumps({'CFBundleIdentifier': 'open330.haejo.helper'}))
        for name in NATIVE:
            write(app/name, next(iter(preview.MAGICS))+b'fixture')
        for name, version in self.packages.items():
            write(app/SITE/(name+'.dist-info/METADATA'), f'Name: {name}\nVersion: {version}\n'.encode())
        for name in ('skill', 'docs'):
            shutil.copytree(self.root/name, app/RUNTIME/name, ignore=preview.shipped_docs)
        shutil.copytree(self.root/'haejo', app/SITE/'haejo', ignore=preview.ignored)
        write(app/SITE/'haejo/__pycache__/live_runtime.cpython-314.pyc', b'cached')
        return {'live_enabled': True, 'relocated_import': {'haejo': str(app/SITE/'haejo/__init__.py')},
                'scope': 'local_relocatable_developer_preview'}

    def build(self, **kwargs):
        return live.build(self.output, 'Fixture', TAG, TEAM, baseline=self.baseline, source_base=BASE, **kwargs)

    def cli(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            live.main(['--output', str(self.output), '--identity', 'Fixture', '--tag', TAG, '--team-id', TEAM,
                       '--report', str(self.report), '--baseline', str(self.baseline), '--source-base', BASE])

    def test_complete_private_build_attests_version_source_inventory_and_every_signature(self):
        self.cli()
        report = json.loads(self.report.read_text())
        self.assertEqual('passed', report['status'])
        self.assertEqual(0o600, self.report.stat().st_mode & 0o777)
        self.assertNotIn(str(self.folder), self.report.read_text())
        plist = plistlib.loads((self.output/'Contents/Info.plist').read_bytes())
        manifest = json.loads((self.output/'Contents/Resources/first-run-source.json').read_text())
        self.assertEqual(('10', 'preview.10', TAG),
                         (plist['CFBundleVersion'], plist['HaejoBuildVariant'], plist['HaejoReleaseTag']))
        self.assertEqual((COMMIT, TREE, BASE), (manifest['workspace_commit'], manifest['source_tree'], manifest['source_base']))
        self.assertEqual((COMMIT, TREE), (plist['HaejoSourceCommit'], plist['HaejoSourceTree']))
        self.assertEqual(hashlib.sha256(json.dumps(manifest['files'], sort_keys=True).encode()).hexdigest(),
                         plist['HaejoOnboardingSourceDigest'])
        self.assertEqual(manifest['digest'], report['source_digest'])
        self.assertEqual(live.CHANNEL, manifest['channel'])
        self.assertEqual('main_app_only', report['audio_policy']['audio_input'])
        self.assertEqual(['0', '0'], self.env)
        self.assertEqual(self.packages, report['distribution_inventory']['distributions'])
        self.assertEqual(12, manifest['inventory_compatibility']['previous_distribution_count'])
        self.assertEqual(report['distribution_inventory'], manifest['distribution_inventory'])
        self.assertIsNone(report['baseline_team'])
        self.assertEqual(2, self.sources.call_count)
        self.assertFalse(any(report[k] for k in ('notarized', 'uploaded', 'installed', 'gui_launched', 'publication_verified')))
        self.assertTrue(report['all_packaged_macho_timestamped'])
        self.assertEqual(len(NATIVE), report['packaged_macho_count'])
        signed = [argv for argv in self.commands if '--sign' in argv]
        expected = {self.output/p for p in NATIVE} | {self.output, self.output/HELPER}
        self.assertEqual(expected, {Path(argv[-1]) for argv in signed})
        self.assertEqual(str(self.output), signed[-1][-1])
        self.assertEqual({self.output, self.output/MAIN}, set(self.signatures))
        for argv in signed:
            self.assertIn('--timestamp', argv)
            self.assertNotIn('--timestamp=none', argv)
            self.assertIn('runtime', argv)
        anchored = [argv for argv in self.commands if '--verify' in argv and '100.6.1.13' in ' '.join(argv)]
        self.assertEqual(expected, {Path(argv[-1]) for argv in anchored})

    def test_unset_switch_or_invalid_identity_rejected_before_report_or_helper(self):
        for value in ('0', '', 'true'):
            with mock.patch.dict(os.environ, {'HAEJO_ENABLE_LIVE': value}), self.assertRaises(SystemExit):
                self.cli()
        for identity in ('', ' ', '-', '--flag'):
            with self.assertRaises(ValueError):
                live.build(self.output, identity, TAG, TEAM)
        self.assertFalse(self.report.exists())
        self.assertFalse(self.output.exists())
        self.assertFalse(self.commands)

    def test_dirty_or_wrong_source_fails_before_helper_and_redacts_failure_report(self):
        self.sources.side_effect = RuntimeError('dirty tree at '+str(self.root))
        with self.assertRaisesRegex(RuntimeError, 'dirty'):
            self.cli()
        self.assertFalse(self.commands)
        self.assertFalse(self.output.exists())
        self.assertEqual('failed', json.loads(self.report.read_text())['status'])
        self.assertNotIn(str(self.root), self.report.read_text())
        self.sources.side_effect = None
        # Even a simulated clean git status cannot hide changed file bytes.
        (self.root/'haejo/live_runtime.py').write_text('changed')
        self.snapshot['files']['haejo/live_runtime.py'] = hashlib.sha256(b'changed').hexdigest()
        with self.assertRaisesRegex(RuntimeError, 'committed tree'):
            self.build()
        self.standalone.assert_not_called()

    def test_source_drift_during_build_prevents_a_pass(self):
        self.sources.side_effect = [self.snapshot, {**self.snapshot, 'workspace_commit': 'd'*40}]
        with self.assertRaisesRegex(RuntimeError, 'source tree changed'):
            self.build()

    def test_preflight_rejects_ignored_local_inputs_and_changed_docs_link(self):
        for name in ('haejo/.env', 'docs/.DS_Store', 'skill/private.key'):
            path = self.root/name
            path.write_text('local')
            with self.assertRaisesRegex(RuntimeError, 'uncommitted'):
                self.build()
            path.unlink()
        (self.root/'skill/docs').unlink()
        (self.root/'skill/docs').symlink_to(self.folder)
        with self.assertRaisesRegex(RuntimeError, 'skill/docs'):
            self.build()
        self.standalone.assert_not_called()
        self.assertFalse(self.commands)

    def test_both_docs_copies_and_all_python_and_guide_files_match_exactly(self):
        self.build()
        files = live.checked_sources(self.root)['files']
        for name in (RUNTIME+'/skill/docs/haejo-live.md', RUNTIME+'/docs/haejo-live.md', RUNTIME+'/README.ko.md',
                     SITE+'/haejo/live_runtime.py', RUNTIME+'/skill/SKILL.md'):
            path = self.output/name
            data = path.read_bytes()
            path.unlink()
            with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, 'missing or changed'):
                live.require_packaged_sources(self.output, files)
            path.write_bytes(data)
        extra = self.output/RUNTIME/'skill/local.note'
        extra.write_text('private')
        with self.assertRaisesRegex(RuntimeError, 'unexpected packaged'):
            live.require_packaged_sources(self.output, files)
        extra.unlink()
        extra.symlink_to(self.root/'LICENSE')
        with self.assertRaisesRegex(RuntimeError, 'symlink'):
            live.require_packaged_sources(self.output, files)

    def test_wrong_baseline_team_never_runs_helper(self):
        self.baseline = self.folder/'baseline.app'
        info(self.baseline)
        with mock.patch.object(live, 'signature_details', return_value={'team': 'AAAAAAAAAA'}):
            with self.assertRaisesRegex(RuntimeError, 'team'):
                self.build()
        self.assertFalse(self.env)
        self.standalone.assert_not_called()

    def test_missing_extras_and_baseline_removal_fail_before_timestamp_signing(self):
        self.environment.side_effect = RuntimeError('missing extras')
        with self.assertRaisesRegex(RuntimeError, 'extras'):
            self.build()
        self.assertFalse(self.env)
        self.environment.side_effect = None
        del self.packages['greenlet']
        with self.assertRaisesRegex(RuntimeError, 'greenlet'):
            self.build()
        self.assertFalse(any('--sign' in argv for argv in self.commands))

    def test_runtime_extension_cannot_hold_entitlements(self):
        self.signatures[self.output/NATIVE[-1]] = plistlib.dumps({preview.AUDIO_INPUT: True})
        with self.assertRaisesRegex(RuntimeError, '_greenlet.so must hold no entitlements'):
            self.build()


if __name__ == '__main__':
    unittest.main()
