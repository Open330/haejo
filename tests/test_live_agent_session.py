"""Haejo Live agent mode session: reviewed drafts go to one chosen Tend agent on a deliberate click.

tests/fixtures/live_agent_session.swift is compiled with the real setup/LiveAgentSession.swift
and LiveText, LiveSpeechDriving, LiveSpeechEvent and LiveSpeechReason copied verbatim from
setup/LiveController.swift and setup/LiveSpeech.swift. Speech and transport are fakes that
only record; nothing is spoken, sent, launched or shown.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SESSION = ROOT / 'setup/LiveAgentSession.swift'
FIXTURE = ROOT / 'tests/fixtures/live_agent_session.swift'
SWIFTC = shutil.which('swiftc')


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def declaration(source, signature):
    """`signature` through its balanced closing brace."""
    start = source.index(signature)
    depth = 0
    for index in range(source.index('{', start), len(source)):
        depth += {'{': 1, '}': -1}.get(source[index], 0)
        if depth == 0:
            return source[start:index + 1]
    raise AssertionError('unbalanced ' + signature)


def support():
    controller = (ROOT / 'setup/LiveController.swift').read_text()
    speech = (ROOT / 'setup/LiveSpeech.swift').read_text()
    parts = [declaration(controller, 'enum LiveText {'),
             declaration(controller, '@MainActor protocol LiveSpeechDriving: AnyObject {'),
             declaration(speech, 'enum LiveSpeechEvent: Equatable, Sendable {'),
             declaration(speech, 'enum LiveSpeechReason {')]
    return 'import Foundation\n\n' + '\n\n'.join(parts) + '\n'


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return ['-target', f'arm64-apple-macos{found.group(1)}'] if found else []


class AgentSessionSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SESSION.read_text())

    def test_no_processes_ui_intent_or_logging(self):
        for forbidden in ('import AppKit', 'NSApp', 'Process(', 'posix_spawn', 'URLSession', 'print(', 'NSLog',
                          'os_log', 'Logger', 'AXUIElement', 'Safari', 'LiveIntent', 'classify', 'UserDefaults',
                          'FileManager'):
            self.assertNotIn(forbidden, self.source)

    def test_shared_api(self):
        for text in ('struct LiveAgentDestination: Equatable, Sendable',
                     'let pane: String\n    let agentSessionID: String\n    let kind: String\n'
                     '    let project: String\n    let session: String\n    let socket: String',
                     'struct LiveAgentRequest: Equatable, Sendable',
                     'case queued(String), unavailable, changed, uncertain',
                     'protocol LiveAgentTransport: Sendable',
                     'func destinations() async throws -> [LiveAgentDestination]',
                     'func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery',
                     '@MainActor final class LiveAgentSession',
                     'init(speech: LiveSpeechDriving, transport: any LiveAgentTransport, '
                     'available: @escaping @MainActor () -> Bool)',
                     'func confirm(approvalID id: UInt64)', 'static let limit = 2000'):
            self.assertIn(text, self.source)

    def test_one_send_site_with_a_fresh_dispatch_id(self):
        self.assertEqual(1, self.source.count('transport.send('))
        self.assertEqual(1, self.source.count('UUID()'))
        confirm = declaration(self.source, 'func confirm(approvalID id: UInt64)')
        self.assertIn('let ready = approvalID, ready == id', confirm)

    def test_send_task_checks_before_the_transport(self):
        confirm = declaration(self.source, 'func confirm(approvalID id: UInt64)')
        self.assertLess(confirm.index('handOff(current) == true'), confirm.index('transport.send('))
        hand_off = declaration(self.source, 'private func handOff(_ current: UInt64) -> Bool')
        for text in ('current == sendGeneration', 'Task.isCancelled', 'isOpen', 'available()'):
            self.assertIn(text, hand_off)

    def test_no_automatic_resend(self):
        delivered = declaration(self.source, 'private func delivered(')
        self.assertNotIn('confirm(', delivered)
        self.assertNotIn('transport.send(', delivered)

    def test_cross_open_marker_is_only_a_process_hash(self):
        self.assertIn('private var possiblyDelivered: Int?', self.source)
        pending_key = declaration(self.source, 'private static func pendingKey(')
        for text in ('Hasher()', 'combine(text)', 'combine(destination.agentSessionID)', 'combine(execute)'):
            self.assertIn(text, pending_key)
        self.assertNotIn('possiblyDelivered', declaration(self.source, 'private func reset()'))
        self.assertIn('possiblyDelivered = nil', declaration(self.source, 'private func handOff('))

    def test_remembered_destination_is_only_a_salted_hash(self):
        self.assertIn('private var lastDelivered: Int?', self.source)
        self.assertIn('private let identitySalt = UInt64.random(', self.source)
        key = declaration(self.source, 'private func identityKey(')
        for text in ('Hasher()', 'combine(identitySalt)', 'combine(destination.pane)',
                     'combine(destination.agentSessionID)', 'combine(destination.kind)',
                     'combine(destination.project)', 'combine(destination.session)', 'combine(destination.socket)'):
            self.assertIn(text, key)
        # Kept across close, never with the draft; set only for a queued, hand-picked agent.
        self.assertNotIn('lastDelivered', declaration(self.source, 'private func reset()'))
        self.assertEqual(1, self.source.count('lastDelivered = identityKey('))
        queued = declaration(self.source, 'private func delivered(')
        self.assertIn('if chosenByHand == destination { lastDelivered = identityKey(destination) }', queued)
        self.assertLess(queued.index('case .queued'), queued.index('lastDelivered = identityKey('))
        self.assertLess(queued.index('lastDelivered = identityKey('), queued.index('case .uncertain'))

    def test_preselection_only_on_the_first_roster_and_never_sends(self):
        fetched = declaration(self.source, 'private func fetched(')
        self.assertIn('if first, let remembered, selected == nil, !personChose, available(), !sending {', fetched)
        for forbidden in ('confirm(', 'transport.send(', 'execute =', 'held =', 'acknowledged ='):
            self.assertNotIn(forbidden, fetched)
        self.assertIn('initialFetch = refreshing ? fetchGeneration : nil', declaration(self.source, 'func open('))

    def test_progressive_listing_is_optional_and_never_sends_or_picks(self):
        for text in ('struct LiveAgentScan: Equatable, Sendable', 'case scanning', 'case complete', 'case partial',
                     'protocol LiveAgentProgressiveTransport: LiveAgentTransport',
                     'func scan(_ update: @escaping @Sendable (LiveAgentScan) async -> Void) async throws -> LiveAgentScan',
                     'if let progressive = transport as? any LiveAgentProgressiveTransport',
                     'result = try await transport.destinations()'):
            self.assertIn(text, self.source)
        arrived = declaration(self.source, 'private func arrived(')
        self.assertIn('current == fetchGeneration, isOpen, refreshing || scanning', arrived)
        for forbidden in ('confirm(', 'transport.send(', 'execute =', 'held =', 'acknowledged =', 'draft =',
                          'isPreselected = true', 'lastDelivered', 'personChose', 'locked ='):
            self.assertNotIn(forbidden, arrived)
        fetched = declaration(self.source, 'private func fetched(')
        # Only a complete roster may preselect or forget the remembered agent.
        self.assertIn('let first = initialFetch == current && complete', fetched)
        self.assertIn('if complete, lastDelivered != nil, remembered == nil { lastDelivered = nil }', fetched)
        # The send still needs the target in the confirmed list at hand-off.
        self.assertIn('destinations.contains(target)', declaration(self.source, 'private func handOff(_ current: UInt64) -> Bool'))
        for name in ('approvalID', 'canReview'):
            guard = declaration(self.source, f'var {name}:')
            self.assertIn('!refreshing', guard)
            self.assertIn('destinations.contains(selected)', guard)

    def test_pin_is_only_an_on_screen_pick(self):
        self.assertIn('var pinnedMatch: ((LiveAgentDestination) -> Bool)?', self.source)
        offer = declaration(self.source, 'private func offerPin(')
        self.assertIn('guard let pinnedMatch, fresh, !pinSpent, selected == nil, !personChose, available(), !sending,',
                      offer)
        self.assertIn('uniqueMatch(in: roster, pinnedMatch)', offer)
        for forbidden in ('confirm(', 'transport.send(', 'execute =', 'held =', 'acknowledged =', 'draft =',
                          'lastDelivered', 'isPreselected = true', 'select(', 'changed()'):
            self.assertNotIn(forbidden, offer)
        fetched = declaration(self.source, 'private func fetched(')
        # The pin replaces the .11 memory while set; the memory is still only forgotten by a complete roster.
        self.assertLess(fetched.index('if let pinnedMatch {'),
                        fetched.index('} else if first, let remembered, selected == nil, !personChose'))
        self.assertIn('offerPin(in: unique, fresh: initialFetch == current)', declaration(self.source, 'private func arrived('))
        self.assertIn('pinSpent = false', declaration(self.source, 'private func reset()'))
        self.assertNotIn('pinSpent = false', offer)

    def test_speech_callbacks_never_send(self):
        for text in ('var onAcceptedSpeech: ((String) -> Void)?', 'var onFreshSpeech: ((String) -> Void)?'):
            self.assertIn(text, self.source)
        heard = declaration(self.source, 'private func heard(')
        self.assertIn('let released = phase == .finalizing', heard)
        self.assertLess(heard.index('let released = phase == .finalizing'), heard.index('endSpeech()'))
        self.assertLess(heard.index('changed()\n            if let accepted { announce('),
                        heard.index('case .unavailable'))
        announce = declaration(self.source, 'private func announce(')
        self.assertLess(announce.index('onAcceptedSpeech?('), announce.index('onFreshSpeech?('))
        self.assertIn('guard standalone, still() else { return }', announce)
        for forbidden in ('confirm(', 'transport.send(', 'armed', 'held =', 'execute ='):
            self.assertNotIn(forbidden, announce)

    def test_korean_wording(self):
        self.assertNotIn('"검토"', self.source)
        self.assertIn('"작업 실행" : "질문"', self.source)
        self.assertNotIn('습니다', self.source)


class AgentSessionFixtureTests(unittest.TestCase):
    def test_fixture_cannot_hang(self):
        fixture = code(FIXTURE.read_text())
        # A bare `await pause()` resolves to Darwin's blocking pause(2).
        self.assertIsNone(re.search(r'(?<![\w.])pause\(', fixture))
        self.assertIn('Thread.detachNewThread', fixture)
        self.assertIn('exit(2)', fixture)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class AgentSessionBehaviourTests(unittest.TestCase):
    def run_checks(self, version):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'Support.swift').write_text(support())
            shutil.copy2(SESSION, folder / 'LiveAgentSession.swift')
            shutil.copy2(FIXTURE, folder / 'main.swift')
            built = subprocess.run([SWIFTC, *target(), '-swift-version', version, 'Support.swift',
                                    'LiveAgentSession.swift', 'main.swift', '-o', 'check'],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            env = {'PATH': '/usr/bin:/bin', 'HOME': str(folder), 'TMPDIR': str(folder)}
            result = subprocess.run([str(folder / 'check')], capture_output=True, text=True, timeout=120, env=env)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-agent-session-pass', result.stdout)
            # The short progressive-listing checks run as their own process, inside the same watchdog.
            progressive = subprocess.run([str(folder / 'check'), 'progressive'], capture_output=True, text=True,
                                         timeout=120, env=env)
            self.assertEqual(0, progressive.returncode, progressive.stdout + progressive.stderr)
            self.assertIn('live-agent-progressive-pass', progressive.stdout)
            self.assertNotIn('live-agent-session-pass', progressive.stdout)

    def test_swift6(self):
        self.run_checks('6')

    def test_swift5(self):
        self.run_checks('5')


if __name__ == '__main__':
    unittest.main()
