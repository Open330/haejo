"""A failed agent connection names the folder that stopped the real installer."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = '''import Foundation
let args = CommandLine.arguments
let home = URL(fileURLWithPath: args[1])
let environment = args.count > 2 ? ["CODEX_HOME": args[2]] : [:]
switch agentConnectionBlocker(home: home, environment: environment) {
case nil: print("none")
case .readOnly(let path)?: print("readOnly " + path)
case .notAFolder(let path)?: print("notAFolder " + path)
}
if let blocker = agentConnectionBlocker(home: home, environment: environment) { print(blocker.text(home: home)) }
'''


@unittest.skipUnless(sys.platform == 'darwin', 'macOS Swift required')
@unittest.skipIf(hasattr(os, 'geteuid') and os.geteuid() == 0, 'root can write anywhere')
class ConnectionBlockerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.folder = Path(temporary.name).resolve()
        cls.repo = cls.folder / 'runtime'
        shutil.copytree(ROOT / 'skill', cls.repo / 'skill', symlinks=True)
        launcher = cls.repo / 'launcher/haejo'
        launcher.parent.mkdir()
        launcher.write_text('#!/bin/sh\n')
        launcher.chmod(0o755)
        source = cls.folder / 'main.swift'
        source.write_text(CHECK)
        cls.binary = cls.folder / 'check'
        subprocess.run(['swiftc', str(ROOT / 'setup/PermissionState.swift'), str(source), '-o', str(cls.binary)],
                       check=True, capture_output=True, timeout=180)

    def home(self, name):
        home = self.folder / name
        home.mkdir()
        return home

    def install(self, home, **extra):
        return subprocess.run(['/bin/bash', str(self.repo / 'skill/install.sh')], capture_output=True, timeout=30,
                              env={'PATH': '/usr/bin:/bin', 'HOME': str(home), **extra}).returncode

    def blocker(self, home, *extra):
        run = subprocess.run([str(self.binary), str(home), *extra],
                             check=True, capture_output=True, text=True, timeout=10)
        return run.stdout.splitlines()

    def test_new_home_connects_and_has_no_blocker(self):
        home = self.home('new')
        self.assertEqual(['none'], self.blocker(home))
        self.assertEqual(0, self.install(home))
        self.assertEqual(['none'], self.blocker(home))

    def test_read_only_folder_is_named(self):
        home = self.home('read-only')
        locked = home / '.claude'
        locked.mkdir()
        locked.chmod(0o555)
        self.addCleanup(locked.chmod, 0o755)
        self.assertNotEqual(0, self.install(home))
        kind, text = self.blocker(home)
        self.assertEqual(f'readOnly {locked}', kind)
        self.assertIn('‘~/.claude’', text)
        self.assertNotIn(str(home), text)

    def test_broken_skills_link_is_named(self):
        home = self.home('broken-link')
        skills = home / '.claude/skills'
        skills.parent.mkdir()
        skills.symlink_to(self.folder / 'gone/skills')
        self.assertNotEqual(0, self.install(home))
        self.assertEqual(f'notAFolder {skills}', self.blocker(home)[0])

    def test_file_in_place_of_a_folder_is_named(self):
        home = self.home('file')
        (home / '.local').write_text('x')
        self.assertNotEqual(0, self.install(home))
        self.assertEqual(f'notAFolder {home / ".local"}', self.blocker(home)[0])

    def test_relocated_agent_folder_is_checked(self):
        home = self.home('relocated')
        codex = self.folder / 'codex-home'
        codex.mkdir()
        codex.chmod(0o555)
        self.addCleanup(codex.chmod, 0o755)
        self.assertNotEqual(0, self.install(home, CODEX_HOME=str(codex)))
        self.assertEqual(f'readOnly {codex}', self.blocker(home, str(codex))[0])

    def test_read_only_folder_with_finished_links_still_stops_the_installer(self):
        for place in ('.local/bin', '.claude/skills'):
            with self.subTest(place):
                home = self.home('finished-' + place.replace('/', '-'))
                self.assertEqual(0, self.install(home))
                (home / '.codex/skills/해줘').unlink()
                locked = home / place
                locked.chmod(0o555)
                self.addCleanup(locked.chmod, 0o755)
                self.assertNotEqual(0, self.install(home))
                self.assertFalse((home / '.codex/skills/해줘').is_symlink())
                self.assertEqual(f'readOnly {locked}', self.blocker(home)[0])


if __name__ == '__main__':
    unittest.main()
