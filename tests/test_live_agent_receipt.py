"""Haejo Live agent mode: LiveAgentSession.lastQueued is kept only for Tend's exact receipt.

tests/fixtures/live_agent_receipt.swift is compiled with the real setup/LiveAgentSession.swift and
the support declarations tests/test_live_agent_session.py takes verbatim from the real sources.
Speech and transport are fakes; nothing is spoken, sent, launched, shown or stored.
"""
from pathlib import Path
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

SESSION = ROOT / 'setup/LiveAgentSession.swift'
FIXTURE = ROOT / 'tests/fixtures/live_agent_receipt.swift'
SWIFTC = shutil.which('swiftc')


class AgentReceiptSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = base.code(SESSION.read_text())

    def test_only_an_in_memory_agent_and_dispatch_id(self):
        self.assertIn('private(set) var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)?',
                      self.source)
        self.assertEqual(1, self.source.count('lastQueued = (destination: destination, dispatchID: request.dispatchID)'))
        delivered = base.declaration(self.source, 'private func delivered(')
        exact = 'let exact = id == "dispatch-" + request.dispatchID.uuidString.lowercased()'
        self.assertIn(exact, delivered)
        self.assertLess(delivered.index('case .queued'), delivered.index(exact))
        self.assertLess(delivered.index(exact), delivered.index('case .uncertain'))
        self.assertIn('if exact { lastQueued =', delivered)

    def test_cleared_on_every_change(self):
        for signature in ('private func reset()', 'func stop()', 'func select(', 'func edit(',
                          'func setExecute(', 'func confirm(approvalID id: UInt64)', 'private func delivered(',
                          'private func heard('):
            self.assertIn('lastQueued = nil', base.declaration(self.source, signature), signature)


class AgentReceiptFixtureTests(unittest.TestCase):
    def test_fixture_cannot_hang(self):
        fixture = base.code(FIXTURE.read_text())
        self.assertIsNone(base.re.search(r'(?<![\w.])pause\(', fixture))
        self.assertIn('Thread.detachNewThread', fixture)
        self.assertIn('exit(2)', fixture)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class AgentReceiptBehaviourTests(unittest.TestCase):
    def run_checks(self, version):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'Support.swift').write_text(base.support())
            shutil.copy2(SESSION, folder / 'LiveAgentSession.swift')
            shutil.copy2(FIXTURE, folder / 'main.swift')
            built = subprocess.run([SWIFTC, *base.target(), '-swift-version', version, 'Support.swift',
                                    'LiveAgentSession.swift', 'main.swift', '-o', 'check'],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(folder / 'check')], capture_output=True, text=True, timeout=120,
                                    env={'PATH': '/usr/bin:/bin', 'HOME': str(folder), 'TMPDIR': str(folder)})
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-agent-receipt-pass', result.stdout)

    def test_swift6(self):
        self.run_checks('6')

    def test_swift5(self):
        self.run_checks('5')


if __name__ == '__main__':
    unittest.main()
