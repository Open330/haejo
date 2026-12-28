"""Haejo Live agent mode: LiveAgentDefaults keeps only salted digests, a version and three flags.

tests/fixtures/live_agent_defaults.swift is compiled with the real setup/LiveAgentDefaults.swift and the
real LiveAgentDestination and LiveText declarations. It uses an in-memory UserDefaults only; nothing is
written to the person's settings, sent, shown or launched.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
try:
    import test_live_agent_session as base
finally:
    sys.path.remove(str(ROOT / 'tests'))

DEFAULTS = ROOT / 'setup/LiveAgentDefaults.swift'
SESSION = ROOT / 'setup/LiveAgentSession.swift'
CONTROLLER = ROOT / 'setup/LiveController.swift'
FIXTURE = ROOT / 'tests/fixtures/live_agent_defaults.swift'
SWIFTC = shutil.which('swiftc')


def support():
    controller = CONTROLLER.read_text()
    session = SESSION.read_text()
    parts = [base.declaration(controller, 'enum LiveText {'),
             base.declaration(session, 'struct LiveAgentDestination: Equatable, Sendable {')]
    return 'import Foundation\n\n' + '\n\n'.join(parts) + '\n'


class AgentDefaultsSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = base.code(DEFAULTS.read_text())

    def test_no_ui_processes_network_or_logging(self):
        for forbidden in ('import AppKit', 'import SwiftUI', 'NSApp', 'Process(', 'posix_spawn', 'URLSession',
                          'print(', 'NSLog', 'os_log', 'Logger', 'FileManager', 'LiveAgentRequest', 'send(',
                          'Task {', 'DispatchQueue', 'NSUbiquitous', 'CloudKit', 'Keychain', 'SecItem'):
            self.assertNotIn(forbidden, self.source, forbidden)

    def test_contract_surface(self):
        for signature in ('@MainActor\nfinal class LiveAgentDefaults {',
                          'init(defaults: UserDefaults = .standard)',
                          'var hasPin: Bool {', 'var quickQuestions: Bool {', 'var quickSave: Bool {',
                          'var quickTasks: Bool {',
                          'func matches(_ target: LiveAgentDestination) -> Bool',
                          'func pin(_ target: LiveAgentDestination)', 'func clear()',
                          'func setQuickQuestions(_ enabled: Bool)', 'func setQuickSave(_ enabled: Bool)',
                          'func setQuickTasks(_ enabled: Bool)',
                          'nonisolated static func prefers(_ pane: String, _ socket: String) -> Bool'):
            self.assertIn(signature, self.source, signature)

    def test_written_values_are_digests_version_and_flags_only(self):
        write = base.declaration(self.source, 'private func write(')
        values = re.findall(r'"(\w+)": ([^,\n]+),', write)
        self.assertEqual(['v', 'salt', 'pin', 'order', 'questions', 'save', 'tasks'], [key for key, _ in values])
        for _, value in values:
            self.assertNotIn('target', value)
        flags = dict(values)
        self.assertEqual('Self.version', flags['v'])
        self.assertEqual('record.save && record.questions', flags['save'])
        self.assertEqual('record.tasks && record.questions', flags['tasks'])
        self.assertEqual(1, self.source.count('defaults.set('))
        self.assertNotIn('.pane', write)
        self.assertNotIn('.socket', write)

    def test_digests_are_salted_domain_separated_and_length_delimited(self):
        self.assertIn('import CryptoKit', self.source)
        self.assertIn('SymmetricKey(size: .bits256)', base.declaration(self.source, 'func pin('))
        identity = base.declaration(self.source, 'private nonisolated static func identity(')
        for field in ('pane', 'agentSessionID', 'kind', 'project', 'session', 'socket'):
            self.assertIn('target.' + field, identity)
        ordering = base.declaration(self.source, 'private nonisolated static func ordering(')
        self.assertIn('[pane, socket]', ordering)
        self.assertNotEqual(re.search(r'"([^"]+identity)"', identity).group(1),
                            re.search(r'"([^"]+order)"', ordering).group(1))
        hashing = base.declaration(self.source, 'private nonisolated static func hash(')
        self.assertIn('UInt64(bytes.count).bigEndian', hashing)
        self.assertIn('add(salt)', hashing)

    def test_strict_schema(self):
        record = base.declaration(self.source, 'private nonisolated static func record(')
        for needle in ('Set(stored.keys) == (current ? fields : legacyFields)', '!isBoolean(v)',
                       'CFNumberIsFloatType(number as CFNumber) == false',
                       'let current = number.intValue == version', 'let legacy = number.intValue == legacyVersion',
                       'guard current || legacy,', 'let tasks = current ? flag(stored["tasks"]) : false',
                       '!save || questions', '!tasks || questions'):
            self.assertIn(needle, record)
        self.assertIn('data.count == SHA256.byteCount', base.declaration(self.source, 'func digest('))
        self.assertIn('nonisolated static let version = 2\n', self.source)
        self.assertIn('nonisolated static let legacyVersion = 1\n', self.source)
        self.assertIn('legacyFields: Set<String> = ["v", "salt", "pin", "order", "questions", "save"]\n',
                      self.source)
        self.assertIn('fields: Set<String> = ["v", "salt", "pin", "order", "questions", "save", "tasks"]\n',
                      self.source)

    def test_v1_digest_domains_are_kept_for_migration(self):
        # A .12 (v1) pin must still match after the schema moved to v2, so the
        # identity and ordering domains may not change with the schema version.
        identity = base.declaration(self.source, 'private nonisolated static func identity(')
        ordering = base.declaration(self.source, 'private nonisolated static func ordering(')
        self.assertIn('"haejo.live.agent-defaults.v1.identity"', identity)
        self.assertIn('"haejo.live.agent-defaults.v1.order"', ordering)

    def test_quick_tasks_is_a_separate_consent(self):
        tasks = base.declaration(self.source, 'func setQuickTasks(')
        self.assertIn('guard var record = Self.record(in: defaults) else { return }', tasks)
        self.assertIn('if enabled && !record.questions { return }', tasks)
        self.assertIn('record.tasks = enabled', tasks)
        self.assertNotIn('record.save', tasks)
        questions = base.declaration(self.source, 'func setQuickQuestions(')
        self.assertIn('record.save = false', questions)
        self.assertIn('record.tasks = false', questions)
        save = base.declaration(self.source, 'func setQuickSave(')
        self.assertNotIn('record.tasks', save)
        self.assertIn('questions: false, save: false, tasks: false', base.declaration(self.source, 'func pin('))


class AgentDefaultsFixtureTests(unittest.TestCase):
    def test_fixture_is_in_memory_and_cannot_hang(self):
        fixture = base.code(FIXTURE.read_text())
        self.assertNotIn('.standard', fixture)
        self.assertNotIn('suiteName: "', fixture)
        self.assertIn('override func object(forKey', fixture)
        self.assertIn('Thread.detachNewThread', fixture)
        self.assertIn('exit(2)', fixture)
        for call in re.findall(r'LiveAgentDefaults\.prefers\(([^)\n]*)\)', fixture):
            self.assertRegex(call, r', in: \w+$', call)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class AgentDefaultsBehaviourTests(unittest.TestCase):
    def run_checks(self, version):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'Support.swift').write_text(support())
            shutil.copy2(DEFAULTS, folder / 'LiveAgentDefaults.swift')
            shutil.copy2(FIXTURE, folder / 'main.swift')
            built = subprocess.run([SWIFTC, *base.target(), '-swift-version', version, 'Support.swift',
                                    'LiveAgentDefaults.swift', 'main.swift', '-o', 'check'],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(folder / 'check')], capture_output=True, text=True, timeout=120,
                                    env={'PATH': '/usr/bin:/bin', 'HOME': str(folder), 'TMPDIR': str(folder)})
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-agent-defaults-pass', result.stdout)

    def test_swift6(self):
        self.run_checks('6')

    def test_swift5(self):
        self.run_checks('5')


if __name__ == '__main__':
    unittest.main()
