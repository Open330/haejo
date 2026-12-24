"""Menu side of the Live vertical scroll (test only).

Builds tests/fixtures/live_scroll_ui.swift after the stubs of
live_controller_check.swift with a temporary copy of setup/LiveController.swift
and runs its headless session checks: the typed scroll card, its exact match to
the local scroll final, the voice veto, and results that never read as success
unless they are the pressed scroll's own readback. Also checks that the local
scroll grammar is never looser than haejo/live_intent.py. Nothing is drawn,
no window opens, and no app, microphone or screen is touched.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / 'setup/LiveController.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
FIXTURE = ROOT / 'tests/fixtures/live_scroll_ui.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
STUB_END = '@MainActor func run()'

# Accepted, held and unrelated phrases, spaces, case, punctuation and width included.
PHRASES = (
    '맨 위로 스크롤해 줘', '맨 위로 스크롤해 줘.', '맨위로스크롤해줘', '맨  위로 스크롤해 줘', '  맨 위로 스크롤해 줘  ',
    '맨 아래로 스크롤해 주세요', '맨 아래로 가 줘', '맨 아래로 가 주세요', '맨 위로 가 주세요.',
    '위로 조금 스크롤해 줘', '조금 위로 스크롤해 주세요', '아래로 조금 스크롤해줘', '조금 아래로 스크롤해 주세요',
    '아래로 조금 스크롤 해 줘', 'scroll to the top', 'Scroll To The Top', 'scroll to the bottom.',
    'scroll up a little', 'scroll down a little', 'SCROLL DOWN A LITTLE', 'scroll  down a  little',
    'ｓｃｒｏｌｌ ｕｐ ａ ｌｉｔｔｌｅ', '맨 위로 스크롤해 줘?', '맨 위로 스크롤해 줘!', '맨 위로 스크롤해 줘..',
    '맨 위로\t스크롤해 줘', '맨 위로 스크롤해 줘~', '“맨 위로 스크롤해 줘”', '맨 위로 스크롤해 줘 ㅋ',
    '위로 스크롤해 줘', '아래로 스크롤해 줘', '아래로 많이 스크롤해 줘', '아래로 3번 스크롤해 줘',
    '아래로 50% 스크롤해 줘', '맨 위로 스크롤하지 마', '아니 맨 위로 스크롤해 줘', '조금 위로 가 줘',
    '위로 조금 가 줘', '맨 위로 스크롤해', 'scroll up', 'scroll to the top please', 'please scroll to the top',
    "don't scroll down a little", '3번째 줄 금액 15000원으로 바꿔 줘', '검색창 어디야?', '첫 번째 버튼 찾아줘',
    '위로 스크롤 버튼 어디야?', '그만', '', '.', '..',
)


def classify():
    sys.path.insert(0, str(ROOT))
    try:
        from haejo.live_intent import classify as run
    finally:
        sys.path.remove(str(ROOT))
    return run


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def build(folder):
    stubs = STUBS.read_text()
    if STUB_END not in stubs:
        raise RuntimeError(f'{STUBS.name}: marker {STUB_END!r} not found')
    shutil.copy2(CONTROLLER, folder / 'LiveController.swift')
    shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
    (folder / 'main.swift').write_text(stubs.split(STUB_END, 1)[0] + '\n' + FIXTURE.read_text())
    binary = folder / 'scroll'
    built = subprocess.run([SWIFTC, '-swift-version', '6', 'LiveController.swift', 'RuntimeStatus.swift', 'main.swift',
                            '-o', str(binary)], cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


class LiveScrollSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(CONTROLLER.read_text())
        self.session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]

    def test_scroll_never_reaches_money_or_text_paths(self):
        card = self.source.split('struct LiveCard', 1)[1].split('struct LiveScrollPlan', 1)[0]
        scroll = card.split('if reply.kind == "scroll" {', 1)[1].split('\n        }\n', 1)[0]
        for name in ('reply.label == nil', 'reply.amount == nil', 'reply.previous == nil', 'reply.row == nil',
                     'reply.number == nil', 'reply.reference == nil', 'reply.windowFrame != nil',
                     'reply.targetFrame != nil', 'reply.reason == Self.scrollReason'):
            self.assertIn(name, scroll)
        self.assertNotIn('Self.reasons', scroll)
        self.assertNotIn('"scroll"', card.split('static let reasons', 1)[1].split(']', 1)[0])
        # A money card refuses every scroll field before its own checks.
        self.assertIn('guard reply.direction == nil, reply.scrollFrom == nil, reply.scrollTo == nil,', card)
        plan = self.source.split('struct LiveScrollPlan', 1)[1].split('enum LiveScrollGrammar', 1)[0]
        for forbidden in ('amount', 'label', 'row', 'LiveFormat', 'won'):
            self.assertNotIn(forbidden, plan)

    def test_session_binds_card_to_local_scroll(self):
        receive = self.session.split('private func receive(', 1)[1].split('\n    }\n', 1)[0]
        confirm = receive.split('case "confirm":', 1)[1].split('case "held":', 1)[0]
        self.assertIn('guard offered.scroll?.direction == localScroll else { return settle(.protocolError) }', confirm)
        self.assertLess(confirm.index('localScroll'), confirm.index('cardOffered = true'))
        self.assertIn('LiveVoiceCheck.scrollDoubt(voice, plan: plan)', confirm)
        located = receive.split('case "located":', 1)[1].split('case "confirm":', 1)[0]
        self.assertIn('guard localScroll == nil else { return settle(.protocolError) }', located)
        final = self.session.split('private func sendFinal(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('localScroll = LiveScrollGrammar.direction(of: text)', final)
        self.assertLess(final.index('localScroll ='), final.index('environment.channel.final(text)'))
        # The approval path itself is unchanged: pointer, armed, at most one.
        approve = self.session.split('func confirm(byPointer: Bool) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('guard byPointer, let current = card, phase == .confirming, sentKind == nil else { return }', approve)
        self.assertEqual(1, approve.count('environment.channel.confirm(token: current.token)'))

    def test_only_exact_readback_verifies_a_scroll(self):
        verified = self.session.split('case "verified":', 1)[1].split('case "dispatched":', 1)[0]
        for name in ('reply.kind == "scroll"', 'reply.reason == "scroll_matched"',
                     'reply.direction == plan.direction.rawValue', 'reply.scrollFrom == plan.from',
                     'reply.scrollTo == plan.to', 'reply.amount == nil'):
            self.assertIn(name, verified)
        self.assertIn('finish(exact ? .scrollVerified(plan) : .scrollUnverified, keepHighlight: false)', verified)
        finish = self.session.split('private func finish(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('if scrolled != nil { notice = matched ? outcome : .scrollUnverified }', finish)
        # Exactly one place makes a scroll success; finish only compares against it.
        self.assertEqual(2, self.session.count('.scrollVerified('))
        self.assertEqual(1, self.session.count('.scrollVerified(plan)'))
        self.assertIn('scrolled.map { outcome == .scrollVerified($0) } ?? false', finish)

    def test_no_new_timer_or_approval_path(self):
        added = self.source.split('struct LiveScrollPlan', 1)[1].split('enum LiveVoiceDoubt', 1)[0]
        for forbidden in ('Timer', 'DispatchQueue', 'Task', 'environment.after', 'confirm(', 'channel', 'NSEvent'):
            self.assertNotIn(forbidden, added)
        # Scroll state is plain data: set, compared and cleared, never scheduled.
        for line in self.session.splitlines():
            if 'localScroll' in line or 'sentScroll' in line:
                self.assertNotIn('environment.after', line)
        self.assertIn('static let cardLifetime: TimeInterval = 30', self.session)
        self.assertIn('static let cardArmDelay: TimeInterval = 0.6', self.session)

    def test_suggestions_and_compact_placeholder(self):
        self.assertIn('static let suggestions = ["이 화면에 뭐가 있어?", "버튼에 번호 붙여줘"]', self.source)
        run = classify()
        self.assertEqual('locate', run('저장 버튼 어디야?').kind)
        self.assertEqual(('locate', 'button', 2), (run('두 번째 버튼 어디야?').kind, run('두 번째 버튼 어디야?').role,
                                                    run('두 번째 버튼 어디야?').ordinal))
        self.assertIn(': compact ? "예: 저장 버튼 어디야?" : "예: 두 번째 버튼 어디야?"', self.source)
        # A width change alone refreshes it (the harness measures that it is never clipped).
        apply = self.source.split('private func applyWidth(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('updatePlaceholder()', apply)

    def test_refusal_reasons_have_words(self):
        for reason in ('scroll_unit_required', 'scroll_not_supported', 'scroll_area_none', 'scroll_area_ambiguous',
                       'scroll_area_nested', 'scroll_area_covered', 'scroll_area_unreadable', 'scroll_area_incomplete',
                       'scroll_area_not_front', 'scroll_incomplete', 'already_at_top', 'already_at_bottom'):
            self.assertIn(f'"{reason}"', self.source.split('static func scrollReasonText', 1)[1], reason)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveScrollSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.binary, built = build(Path(cls.work.name))
        cls.built = built

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def setUp(self):
        self.assertEqual(0, self.built.returncode, self.built.stderr[-6000:])
        self.assertNotIn('warning:', self.built.stderr)

    def test_session_checks(self):
        result = subprocess.run([str(self.binary)], capture_output=True, text=True, timeout=60,
                                stdin=subprocess.DEVNULL)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn('live-scroll-ui-pass', result.stdout)

    def test_grammar_never_looser_than_classifier(self):
        result = subprocess.run([str(self.binary), '--grammar'], input='\n'.join(PHRASES) + '\n',
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(0, result.returncode, result.stderr)
        local = result.stdout.split('\n')[:len(PHRASES)]
        self.assertEqual(len(PHRASES), len(local), result.stdout)
        run = classify()
        accepted = 0
        for text, mine in zip(PHRASES, local):
            intent = run(text)
            theirs = intent.scroll if intent.kind == 'scroll' else '-'
            self.assertEqual(theirs, mine, repr(text))
            accepted += mine != '-'
        self.assertGreaterEqual(accepted, 15)


if __name__ == '__main__':
    unittest.main()
