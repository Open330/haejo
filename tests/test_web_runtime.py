"""Playwright and Chromium live outside the app and are fetched on request."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from haejo import web_runtime

ROOT = Path(__file__).resolve().parents[1]


def fake_package(package, playwright='1.70.0', revision='1200', *, shell=True):
    driver = package/'driver'/'package'
    driver.mkdir(parents=True)
    (package/'__init__.py').touch()
    (driver/'package.json').write_text(json.dumps({'version': playwright}))
    entries = [{'name': 'chromium', 'revision': revision}]
    if shell:
        entries.append({'name': 'chromium-headless-shell', 'revision': revision})
    (driver/'browsers.json').write_text(json.dumps({'browsers': entries}))


def fake_executable(path, mode=0o700):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'fixture')
    path.chmod(mode)


def fake_run(playwright='1.70.0', pip_code=0, browser_code=0, partial=False, revision='1200'):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if 'install' in command and '--target' in command:
            site = Path(command[command.index('--target')+1])
            if pip_code == 0:
                fake_package(site/'playwright', playwright, revision)
                (site/f'playwright-{playwright}.dist-info').mkdir()
            return subprocess.CompletedProcess(command, pip_code, '', 'no matching distribution')
        browsers = Path(kwargs['env']['PLAYWRIGHT_BROWSERS_PATH'])
        if browser_code == 0 and not partial:
            (browsers/f'chromium-{revision}').mkdir(parents=True, exist_ok=True)
            executable = web_runtime._headless_path(browsers.parent/'site.new'/'playwright', browsers)
            fake_executable(executable)
            if executable.name in ('chrome-headless-shell', 'chrome-headless-shell.exe'):
                executable.with_name('icudtl.dat').write_bytes(b'fixture')
        return subprocess.CompletedProcess(command, browser_code, '', 'download failed')
    run.calls = calls
    return run


class WebRuntime(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)/'Web'

    def test_nothing_installed_names_the_next_command(self):
        state = web_runtime.status(self.root)
        self.assertFalse(state['installed'])
        self.assertFalse(state['ready'])
        self.assertEqual('haejo web install', state['next'])
        self.assertIn('haejo web install', web_runtime.missing_message())

    def test_install_fetches_playwright_then_its_chromium_into_the_data_folder(self):
        run = fake_run()
        state = web_runtime.install(root=self.root, run=run, emit=lambda _: None)
        self.assertTrue(state['ready'], state)
        self.assertEqual('1.70.0', state['playwright'])
        self.assertEqual(['chromium-1200', 'chromium_headless_shell-1200'], state['chromium'])
        pip, browser = run.calls
        self.assertEqual('playwright', pip[0][-1])
        self.assertIn(':all:', pip[0])
        self.assertEqual(['install', 'chromium'], browser[0][-2:])
        self.assertEqual(str(self.root/'browsers'), browser[1]['env']['PLAYWRIGHT_BROWSERS_PATH'])
        self.assertFalse((self.root/'site.new').exists())
        record = json.loads((self.root/'runtime.json').read_text())
        self.assertEqual(web_runtime.python_tag(), record['python'])

    def test_a_named_version_is_requested_exactly_and_a_malformed_one_starts_nothing(self):
        run = fake_run('1.60.0')
        web_runtime.install('1.60.0', root=self.root, run=run, emit=lambda _: None)
        self.assertEqual('playwright==1.60.0', run.calls[0][0][-1])
        refused = fake_run()
        reply = web_runtime.install('1.60; rm', root=self.root, run=refused, emit=lambda _: None)
        self.assertEqual('web_runtime_version_invalid', reply['error'])
        self.assertEqual([], refused.calls)

    def test_a_failed_upgrade_leaves_the_working_install_in_place(self):
        web_runtime.install(root=self.root, run=fake_run('1.60.0'), emit=lambda _: None)
        for failing in (fake_run('1.70.0', pip_code=1), fake_run('1.70.0', browser_code=1)):
            reply = web_runtime.install(root=self.root, run=failing, emit=lambda _: None)
            self.assertEqual('error', reply['type'])
            self.assertEqual('not_started', reply['effect'])
            state = web_runtime.status(self.root)
            self.assertTrue(state['ready'])
            self.assertEqual('1.60.0', state['playwright'])
            self.assertFalse((self.root/'site.new').exists())

    def test_revision_must_match_and_its_executable_must_be_present(self):
        with mock.patch.object(web_runtime.sys, 'platform', 'darwin'), \
             mock.patch.object(web_runtime.platform, 'machine', return_value='arm64'):
            web_runtime.install(root=self.root, run=fake_run(), emit=lambda _: None)
            browsers = self.root/'browsers'
            expected = browsers/'chromium_headless_shell-1200'/'chrome-headless-shell-mac-arm64'/'chrome-headless-shell'
            other = browsers/'chromium_headless_shell-1201'/'chrome-headless-shell-mac-arm64'/'chrome-headless-shell'
            self.assertTrue(expected.is_file())
            expected.unlink()
            fake_executable(other)
            state = web_runtime.status(self.root)
            self.assertTrue(state['installed'])
            self.assertFalse(state['ready'])
            self.assertIn(str(expected), state['reason'])
            fake_executable(expected, 0o600)
            if os.name == 'posix':
                self.assertFalse(web_runtime.status(self.root)['ready'])
            fake_executable(expected)
            self.assertTrue(web_runtime.status(self.root)['ready'])

    def test_claimed_download_without_executable_does_not_replace_healthy_install(self):
        web_runtime.install(root=self.root, run=fake_run('1.60.0'), emit=lambda _: None)
        reply = web_runtime.install(root=self.root, run=fake_run(partial=True, revision='1201'),
                                    emit=lambda _: None)
        self.assertEqual('web_runtime_browser_download_failed', reply['error'])
        self.assertIn('1201', reply['detail'])
        self.assertTrue(web_runtime.status(self.root)['ready'])
        self.assertEqual('1.60.0', web_runtime.read_record(self.root)['playwright'])

    def test_reinstall_forces_repair_when_marker_survived_a_missing_executable(self):
        web_runtime.install(root=self.root, run=fake_run(), emit=lambda _: None)
        browsers = self.root/'browsers'
        executable = web_runtime._headless_path(self.root/'site'/'playwright', browsers)
        revision_folder = executable.relative_to(browsers).parts[0]
        (browsers/revision_folder/'INSTALLATION_COMPLETE').touch()
        executable.unlink()
        run = fake_run()
        state = web_runtime.install(root=self.root, run=run, emit=lambda _: None)
        self.assertTrue(state['ready'])
        self.assertEqual(['install', '--force', 'chromium'], run.calls[1][0][-3:])

    def test_reinstall_repairs_headless_shell_with_missing_icu_data(self):
        with mock.patch.object(web_runtime.sys, 'platform', 'darwin'), \
             mock.patch.object(web_runtime.platform, 'machine', return_value='arm64'):
            web_runtime.install(root=self.root, run=fake_run(), emit=lambda _: None)
            browsers = self.root/'browsers'
            executable = web_runtime._headless_path(self.root/'site'/'playwright', browsers)
            data = executable.with_name('icudtl.dat')
            marker = executable.parent.parent/'INSTALLATION_COMPLETE'
            marker.touch()
            self.assertTrue(web_runtime.status(self.root)['ready'])
            data.unlink()

            download = fake_run()

            def run(command, **kwargs):
                if '--target' in command:
                    return download(command, **kwargs)
                if '--force' in command:
                    data.write_bytes(b'fixture')
                return subprocess.CompletedProcess(command, 0, '', '')

            state = web_runtime.status(self.root)
            self.assertFalse(state['ready'])
            self.assertIn(str(data), state['reason'])
            incomplete = web_runtime.install(root=self.root, run=fake_run(partial=True), emit=lambda _: None)
            self.assertEqual('web_runtime_browser_download_failed', incomplete['error'])
            self.assertIn(str(data), incomplete['detail'])
            state = web_runtime.install(root=self.root, run=run, emit=lambda _: None)
            self.assertTrue(state['ready'], state)
            self.assertTrue(data.is_file())

    def test_checkout_uses_its_configured_browser_cache_and_legacy_executable(self):
        package = self.root/'checkout'/'playwright'
        fake_package(package, '1.40.0', revision='1091', shell=False)
        browsers = self.root/'custom-cache'
        expected = browsers/'chromium-1091'/'chrome-mac'/'Chromium.app'/'Contents'/'MacOS'/'Chromium'
        spec = SimpleNamespace(origin=str(package/'__init__.py'))
        with mock.patch.object(web_runtime.sys, 'platform', 'darwin'), \
             mock.patch.object(web_runtime.platform, 'machine', return_value='arm64'), \
             mock.patch.object(importlib.util, 'find_spec', return_value=spec), \
             mock.patch.dict(web_runtime.os.environ, {'PLAYWRIGHT_BROWSERS_PATH': str(browsers)}):
            state = web_runtime.headless_readiness(self.root)
            self.assertFalse(state['ready'])
            self.assertEqual('python -m playwright install --force chromium', state['next'])
            self.assertIn(str(expected), state['reason'])
            fake_executable(expected)
            self.assertTrue(web_runtime.headless_readiness(self.root)['ready'])

    def test_an_install_for_another_python_asks_for_a_new_install(self):
        web_runtime.install(root=self.root, run=fake_run(), emit=lambda _: None)
        record = json.loads((self.root/'runtime.json').read_text())
        record['python'] = '3.11'
        (self.root/'runtime.json').write_text(json.dumps(record))
        state = web_runtime.status(self.root)
        self.assertFalse(state['ready'])
        self.assertIn('3.11', state['reason'])
        with mock.patch.object(importlib.util, 'find_spec', return_value=None):
            self.assertFalse(web_runtime.activate(self.root))

    def test_activate_adds_the_fetched_packages_after_what_haejo_ships(self):
        web_runtime.install(root=self.root, run=fake_run(), emit=lambda _: None)
        (self.root/'site/playwright/__init__.py').write_text('')
        before = list(sys.path)
        real = importlib.util.find_spec
        seen = []

        def find(name, *args):
            seen.append(name)
            return None if len(seen) == 1 else real(name, *args)
        try:
            with mock.patch.object(importlib.util, 'find_spec', side_effect=find), \
                 mock.patch.dict(web_runtime.os.environ, {}, clear=False), \
                 mock.patch.dict(sys.modules):
                sys.modules.pop('playwright', None)
                if real('playwright') is None:
                    self.assertTrue(web_runtime.activate(self.root))
                else:
                    web_runtime.activate(self.root)
                self.assertEqual(str(self.root/'site'), sys.path[-1])
                self.assertEqual(before, sys.path[:-1])
                self.assertEqual(str(self.root/'browsers'), web_runtime.os.environ['PLAYWRIGHT_BROWSERS_PATH'])
        finally:
            sys.path[:] = before

    def test_remove_deletes_only_the_web_folder(self):
        web_runtime.install(root=self.root, run=fake_run(), emit=lambda _: None)
        (self.root.parent/'Logs').mkdir()
        self.assertTrue(web_runtime.remove(self.root)['removed'])
        self.assertFalse(self.root.exists())
        self.assertTrue((self.root.parent/'Logs').is_dir())
        self.assertFalse(web_runtime.remove(self.root)['removed'])

    def test_the_app_is_built_without_playwright(self):
        spec = importlib.util.spec_from_file_location('distribution_for_web', ROOT/'setup/build_distribution.py')
        sys.path.insert(0, str(ROOT/'setup'))
        try:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(str(ROOT/'setup'))
        self.assertEqual(('native-visual', 'web-bridge'), module.RELEASE_EXTRA_NAMES)
        self.assertNotIn('web', module.RELEASE_EXTRA_NAMES)
        self.assertNotIn('all-extras', (ROOT/'setup/build_distribution.py').read_text())


class WebUploadWithoutTheRuntime(unittest.TestCase):
    def test_an_upload_without_the_web_runtime_names_the_install_command(self):
        import contextlib
        import io
        from haejo import web_upload_cli
        started = mock.Mock(side_effect=AssertionError('upload started without a browser'))
        with mock.patch.object(web_upload_cli, 'load_registration', return_value=object()), \
             mock.patch.object(web_upload_cli, 'execute', started), \
             mock.patch.object(web_runtime, 'headless_readiness',
                               return_value={'ready': False, 'reason': 'Chromium executable is missing',
                                             'next': 'haejo web install'}), \
             mock.patch.object(web_runtime, 'activate', side_effect=AssertionError('not needed')), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            code = web_upload_cli.main(['/private/config.json', '--scope', 'owned', '--yes'])
        reply = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual(1, code)
        self.assertEqual('web_runtime_missing', reply['error'])
        self.assertEqual('not_started', reply['effect'])
        self.assertEqual('haejo web install', reply['next'])
        self.assertIn('Chromium executable', reply['reason'])

    def test_checking_a_registration_needs_no_web_runtime(self):
        import contextlib
        import io
        from types import SimpleNamespace
        from haejo import web_upload_cli
        registration = SimpleNamespace(scope=SimpleNamespace(digest='d'))
        with mock.patch.object(web_upload_cli, 'load_registration', return_value=registration), \
             mock.patch.object(web_runtime, 'headless_readiness', side_effect=AssertionError('not needed')), \
             mock.patch.object(web_runtime, 'activate', side_effect=AssertionError('not needed')), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(0, web_upload_cli.main(['/private/config.json', '--scope', 'owned', '--check']))
        self.assertTrue(json.loads(out.getvalue().splitlines()[-1])['checked'])


if __name__ == '__main__':
    unittest.main()
