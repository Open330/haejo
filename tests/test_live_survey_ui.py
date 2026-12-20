"""Menu side of the read-only Live screen survey (test only).

Builds tests/fixtures/live_survey_ui.swift after the stubs of
live_controller_check.swift with a temporary copy of setup/LiveController.swift
and runs its headless session checks: the closed answer shape, counts and the
numbers really drawn, the 5 s end, clearing on every invalidation, stale and
mismatched answers dropped, and suggestions limited to what the answer made
possible. Also checks that every suggestion the panel can offer parses with
haejo/live_intent.py as the read-only query it claims, and that the real
overlay's showMarks is the protocol's witness. Nothing is drawn, no window
opens, and no app, microphone or screen is touched.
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
OVERLAY = ROOT / 'setup/LiveOverlay.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
FIXTURE = ROOT / 'tests/fixtures/live_survey_ui.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
STUB_END = '@MainActor func run()'
SIGNATURE = 'func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int]'
ROLE_NOUNS = {'버튼': 'button', '링크': 'link', '검색창': 'search', '입력칸': 'text', '체크박스': 'checkbox',
              '라디오 버튼': 'radio', '팝업 버튼': 'popup'}
ORDINALS = {'첫 번째': 1, '두 번째': 2, '세 번째': 3, '네 번째': 4, '다섯 번째': 5, '여섯 번째': 6, '일곱 번째': 7,
            '여덟 번째': 8, '아홉 번째': 9, '열 번째': 10, '11번째': 11, '12번째': 12}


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
    binary = folder / 'survey'
    built = subprocess.run([SWIFTC, '-swift-version', '6', 'LiveController.swift', 'RuntimeStatus.swift', 'main.swift',
                            '-o', str(binary)], cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


class LiveSurveySourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(CONTROLLER.read_text())
        self.session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]

    def test_real_overlay_is_the_witness(self):
        # Same signature in the protocol, its default and the real overlay, so a
        # real LiveOverlay never falls back to the default that draws nothing.
        protocol = self.source.split('protocol LiveOverlayDriving', 1)[1].split('\n}\n', 1)[0]
        self.assertIn(SIGNATURE, protocol)
        default = self.source.split('extension LiveOverlayDriving {', 1)[1].split('\n}\n', 1)[0]
        self.assertIn(SIGNATURE + ' { [] }', default)
        overlay = code(OVERLAY.read_text()).split('final class LiveOverlay {', 1)[1]
        self.assertIn('@discardableResult\n    ' + SIGNATURE + ' {', overlay)
        self.assertIn('extension LiveOverlay: LiveOverlayDriving {}', self.source)

    def test_survey_is_read_only_and_keeps_nothing(self):
        survey = self.session.split('private func survey(', 1)[1].split('\n    }\n', 1)[0]
        for forbidden in ('channel.', 'confirm', 'card =', 'reference', 'remember(', 'sentKind = ', 'unresolved',
                          'setLocateReference', 'overlay.show('):
            self.assertNotIn(forbidden, survey)
        self.assertEqual(1, survey.count('environment.overlay.showMarks('))
        self.assertIn('(found.markKind != nil) == localMarksAsked', survey)
        self.assertIn('let shown = found.requested.filter(drawn.contains)', survey)
        self.assertIn('LiveVoiceCheck.surveyDoubt(voice)', survey)
        # The answer keeps no rects: LiveSurvey holds counts, roles and numbers only.
        model = self.source.split('struct LiveSurvey: Equatable {', 1)[1].split('\n}\n', 1)[0]
        stored = re.findall(r'^    (?:let|var) (\w+): [^{\n]*$', model, re.M)  # stored, not computed
        self.assertEqual(['counts', 'ordered', 'markKind', 'requested'], stored)

    def test_marks_end_with_every_invalidation(self):
        for name in ('private func settleAll()', 'private func finish('):
            body = self.session.split(name, 1)[1].split('\n    }\n', 1)[0]
            self.assertIn('cancelMarks?(); cancelMarks = nil; marksEpoch &+= 1', body, name)
        for name in ('func textEdited()', 'func externalTakeover()', 'func runtimeStopAll()'):
            self.assertIn('endMarks()', self.session.split(name, 1)[1].split('\n    }\n', 1)[0], name)
        self.assertIn('session.isBusy || session.holdsLocateReference || session.showsMarks', self.source)
        self.assertIn('static let marksLifetime: TimeInterval = 5', self.session)

    def test_suggestion_button_only_fills(self):
        handler = self.source.split('@objc private func suggestionPressed(_ sender: NSButton) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('Self.suggestions(for: session).contains(sender.title)', handler)
        self.assertIn('field.stringValue = sender.title', handler)
        for forbidden in ('submit', 'channel', 'pressBegan', 'confirm', 'sendAction'):
            self.assertNotIn(forbidden, handler)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveSurveySessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.binary, cls.built = build(Path(cls.work.name))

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
        self.assertIn('live-survey-ui-pass', result.stdout)

    def test_every_suggestion_parses_as_claimed(self):
        result = subprocess.run([str(self.binary), '--suggestions'], capture_output=True, text=True, timeout=60,
                                stdin=subprocess.DEVNULL)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        lines = [line for line in result.stdout.splitlines() if line]
        self.assertIn('이 화면에 뭐가 있어?', lines)
        run = classify()
        nouns = '|'.join(sorted(map(re.escape, ROLE_NOUNS), key=len, reverse=True))
        ordinals = '|'.join(map(re.escape, ORDINALS))
        seen_roles = set()
        for line in lines:
            intent = run(line)
            find = re.fullmatch(rf'({ordinals}) ({nouns}) 찾아줘', line)
            mark = re.fullmatch(rf'({nouns})에 번호 붙여줘', line)
            if find:
                role = ROLE_NOUNS[find.group(2)]
                self.assertEqual(('locate', role, ORDINALS[find.group(1)]), (intent.kind, intent.role, intent.ordinal), line)
                seen_roles.add(role)
            elif mark:
                self.assertEqual(('survey', ROLE_NOUNS[mark.group(1)]), (intent.kind, intent.role), line)
            else:
                self.assertEqual(('survey', ''), (intent.kind, intent.role), line)
        self.assertEqual(set(ROLE_NOUNS.values()), seen_roles)
        self.assertTrue(any(line.startswith('12번째 ') for line in lines))


if __name__ == '__main__':
    unittest.main()
