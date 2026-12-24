"""Offscreen visual QA of the real Haejo Live panel (test only).

Builds tests/fixtures/live_panel_render.swift with a temporary copy of
setup/LiveController.swift and the stubs from live_controller_check.swift,
draws each panel state in light and dark into PNGs with cacheDisplay and
audits the laid-out views. Nothing is ordered on screen, the app's activation
policy is .prohibited, and no target, microphone or screen pixel is read.

Generate images to inspect:
    .venv/bin/python -B tests/test_live_panel_render.py --output /tmp/haejo-live-render
Stress the narrowest panel (same scenes and file names, compact drawn 360 wide):
    .venv/bin/python -B tests/test_live_panel_render.py --compact-width 360 --output /tmp/haejo-live-render-360
"""
from pathlib import Path
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / 'setup/LiveController.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
HARNESS = ROOT / 'tests/fixtures/live_panel_render.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
MAIN_MARK = '\n// @@ main\n'
STUB_END = '@MainActor func run()'
SCENES = ('idle', 'no-target', 'target-expired', 'listening', 'confirm-arming', 'confirm', 'confirm-soon', 'submit', 'held', 'verified', 'long',
          'voice-correction-unclear', 'voice-lost-words', 'held-malformed-amount', 'held-incomplete-correction',
          # In flight and interruption: preview while talking, waiting after the final,
          # located (ring up or refused), working after one approval, and stops
          # before and after the button.
          'partial-preview', 'thinking', 'located', 'locate-refused', 'working',
          # Slow waits name the elapsed mark passed; closing while working and
          # pinning again keeps the outcome uncertain. Unverified results
          # (unknown after reopen, dispatched) ask for a check, never a repeat.
          'thinking-slow', 'working-slow', 'reopen-uncertain', 'reopen-unknown', 'repin-failed',
          'unknown-early-release', 'unknown-editing', 'unknown-invalid', 'dispatched', 'stop-listening',
          'stop-before-confirm', 'stop-after-press', 'runtime-stop-after-press',
          # Vertical scroll: the card with real positions, its exact readback,
          # no readback (check, never repeat) and a refusal before any card.
          'scroll-confirm', 'scroll-verified', 'scroll-unknown', 'scroll-refused',
          # Read-only survey: counts, numbers really drawn (some left out), their end,
          # none drawn, nothing found, long role lists and a refusal.
          'survey-counted', 'survey-marked', 'survey-marks-ended', 'survey-marks-none', 'survey-empty', 'survey-long',
          'survey-refused',
          # An ordinal asked after the numbers ended: read afresh, found, nothing reused or done.
          'survey-rank-located')
CARD_SCENES = {'confirm-arming', 'confirm', 'confirm-soon', 'submit', 'long', 'scroll-confirm'}
# Drawn again 400 points wide (or --compact-width), as a small or zoomed screen gets them.
COMPACT_SCENES = ('idle', 'no-target', 'target-expired', 'partial-preview', 'confirm-arming', 'confirm', 'confirm-soon', 'submit', 'held',
                  'long', 'located', 'working', 'working-slow', 'reopen-uncertain', 'reopen-unknown', 'repin-failed',
                  'unknown-early-release', 'unknown-editing', 'unknown-invalid', 'dispatched', 'stop-listening',
                  'stop-before-confirm', 'stop-after-press', 'scroll-confirm', 'scroll-verified', 'scroll-unknown',
                  'scroll-refused', 'survey-counted', 'survey-marked', 'survey-marks-ended', 'survey-marks-none',
                  'survey-empty', 'survey-long', 'survey-refused', 'survey-rank-located')
COMPACT_WIDTH = 400
# LiveController.compactWidth: the narrowest panel, rendered by its own run.
NARROWEST_WIDTH = 360
# A calm panel with a target offers the read-only questions; nothing else does.
SUGGESTION_SCENES = {'idle', 'stop-listening', 'stop-before-confirm', 'survey-counted', 'survey-marked',
                     'survey-marks-ended', 'survey-long'}
# In flight, the visible action is 중단, 취소 on a card, or 확인 중단 after the click.
BUSY_SCENES = CARD_SCENES | {'listening', 'partial-preview', 'thinking', 'working', 'thinking-slow', 'working-slow'}
# Only a matched readback or a located place may look like success.
SUCCESS_SCENES = {'verified', 'located', 'scroll-verified', 'survey-counted', 'survey-marked', 'survey-long',
                  'survey-rank-located'}
UNAVAILABLE = 3
# What reviews/round2/qa/panel_latency.py and panel_probe.swift take from the harness.
RUN_LINE = 'exit(MainActor.assumeIsolated { renderRun() })'
PROBE_USES = ('func renderPreviewMount(_ session: LiveSession) -> LivePanelWindow', 'func renderTarget() -> LiveTarget',
              'let renderSpoken = ', 'func renderBitmap(_ view: NSView, scale: Int = 2) -> NSBitmapImageRep?',
              'func renderLuminance(_ rep: NSBitmapImageRep, x: Int, y: Int)', 'func renderTexts(_ view: NSView) -> [String]',
              'func renderCardShown(_ root: NSView) -> Bool')


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


def sources(folder):
    """Writes LiveController.swift (+ companion) and main.swift into folder."""
    companion, main = HARNESS.read_text().split(MAIN_MARK, 1)
    stubs = STUBS.read_text()
    if STUB_END not in stubs:
        raise RuntimeError(f'{STUBS.name}: marker {STUB_END!r} not found')
    stubs = stubs.split(STUB_END, 1)[0]
    (folder / 'LiveController.swift').write_text(CONTROLLER.read_text() + '\n' + companion)
    (folder / 'main.swift').write_text(stubs + '\n' + main)


def build(folder):
    sources(folder)
    flags = ['-swift-version', '6']
    if target():
        flags += ['-target', target()]
    binary = folder / 'render'
    # The controller listens for HaejoRuntimeStatus.stopAll; the file is plain Foundation.
    shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
    built = subprocess.run([SWIFTC, *flags, 'RuntimeStatus.swift', 'LiveController.swift', 'main.swift',
                            '-o', str(binary)],
                           cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


def render(output, compact_width=None):
    """Builds and runs the harness; returns (returncode, stdout+stderr)."""
    with tempfile.TemporaryDirectory() as work:
        binary, built = build(Path(work))
        if built.returncode != 0:
            return 1, built.stderr[-6000:]
        width = [] if compact_width is None else ['--compact-width', str(compact_width)]
        result = subprocess.run([str(binary), '--output', str(output), *width], capture_output=True, text=True,
                                timeout=180, cwd=work, stdin=subprocess.DEVNULL)
        return result.returncode, result.stdout + result.stderr


class LivePanelRenderSourceTests(unittest.TestCase):
    def test_harness_stays_offscreen(self):
        source = code(HARNESS.read_text())
        for forbidden in ('orderFront', 'makeKey', '.run()', 'activate(', '.show()', 'currentTarget', 'installWatchers',
                          'CGWindowList', 'NSScreen', 'ScreenCaptureKit', 'AXUIElement', 'AVAudio', 'SFSpeech',
                          'addGlobalMonitor', 'addLocalMonitor', 'Process(', 'NSWorkspace', 'URLSession',
                          # Interruptions and approvals go through LiveSession, never through events.
                          'NSEvent', 'mouseDown', 'mouseUp', 'performClick', 'sendAction', 'confirmClicked',
                          'stopPressed', 'onClick'):
            self.assertNotIn(forbidden, source)
        for required in ('.prohibited', 'cacheDisplay', 'CGSessionCopyCurrentDictionary', 'isVisible'):
            self.assertIn(required, source)

    def test_inputs_split(self):
        self.assertEqual(1, HARNESS.read_text().count(MAIN_MARK))
        self.assertIn(STUB_END, STUBS.read_text())

    def test_scene_list_matches_harness(self):
        names = re.findall(r'RenderScene\(name: "([^"]+)"', code(HARNESS.read_text()))
        self.assertEqual(list(SCENES), names)
        self.assertLessEqual(CARD_SCENES | BUSY_SCENES | SUCCESS_SCENES | SUGGESTION_SCENES | set(COMPACT_SCENES), set(SCENES))
        compact = re.search(r'let renderCompactScenes = \[([^\]]+)\]', code(HARNESS.read_text())).group(1)
        self.assertEqual(list(COMPACT_SCENES), re.findall(r'"([^"]+)"', compact))

    def test_suggestions_only_fill_and_are_read_only(self):
        source = code(CONTROLLER.read_text())
        listed = re.search(r'static let suggestions = \[([^\]]+)\]', source).group(1)
        suggestions = re.findall(r'"([^"]+)"', listed)
        self.assertEqual(2, len(suggestions))
        sys.path.insert(0, str(ROOT))
        try:
            from haejo.live_intent import classify
        finally:
            sys.path.remove(str(ROOT))
        # The read-only R3 survey questions, in this order: counts first, then numbers.
        self.assertEqual(['이 화면에 뭐가 있어?', '버튼에 번호 붙여줘'], suggestions)
        self.assertEqual([('survey', ''), ('survey', 'button')],
                         [(classify(text).kind, classify(text).role) for text in suggestions])
        handler = source.split('@objc private func suggestionPressed(_ sender: NSButton) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('field.stringValue = sender.title', handler)
        for forbidden in ('submit', 'pressBegan', 'confirm', 'channel', 'speech', 'sendAction', 'performClick',
                          'makeFirstResponder', 'textEdited'):
            self.assertNotIn(forbidden, handler)
        self.assertEqual(1, source.count('#selector(suggestionPressed(_:))'))
        # The target app keeps the keyboard, so the tooltip asks for a click before Return.
        self.assertIn('button.toolTip = "입력창에 채우기만 해요. 입력창을 클릭한 뒤 Return을 눌러야 전달돼요"', source)

    def test_card_cancel_is_only_stop(self):
        source = code(CONTROLLER.read_text())
        cancel = source.split('@objc private func cardCancelPressed() {', 1)[1].split('\n    }\n', 1)[0]
        self.assertEqual('guard session?.card != nil else { return }\n        stopButtonPressed()', cancel.strip())
        self.assertIn('stopButton.isHidden = session.card != nil', source)
        self.assertEqual(1, source.count('#selector(cardCancelPressed)'))
        # The card's own button keeps every rule: pointer only, locked until armed.
        self.assertIn('confirmControl.isEnabled = armed', source)
        self.assertIn('confirmControl.lockedSymbol = "lock.fill"', source)

    def test_latency_probe_inputs_kept(self):
        harness = HARNESS.read_text()
        main = harness.split(MAIN_MARK, 1)[1]
        self.assertEqual(1, main.count(RUN_LINE))
        for use in PROBE_USES:
            self.assertIn(use, harness)
        # The probe adds its own probe* names to the same main.swift.
        self.assertNotRegex(code(harness), r'\b(func|let|var)\s+probe')

    def test_wait_marks_are_display_only(self):
        source = code(CONTROLLER.read_text())
        session = source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]
        self.assertIn('static let waitMarks: [TimeInterval] = [2, 5, 10, 20]', session)
        arm = session.split('private func armWait(', 1)[1].split('\n    }\n', 1)[0]
        # Only the injected one-shot scheduler and clock; it repaints and re-arms, nothing else.
        self.assertEqual(1, arm.count('environment.after('))
        self.assertIn('current == self.generation, self.phase == waiting', arm)
        for forbidden in ('armDeadline', 'restartIdle', 'timings', 'channel', 'overlay', 'speech', 'notice', 'settle',
                          'finish', 'confirm', 'card', 'Task', 'Timer', 'DispatchQueue'):
            self.assertNotIn(forbidden, arm)
        # Armed only after a final or a click that no synchronous reply ended; stopped with every ending.
        final = session.split('private func sendFinal(', 1)[1].split('\n    }\n', 1)[0]
        self.assertLess(final.index('guard current == generation, phase == .thinking else { return }'),
                        final.index('armWait(since: handed)'))
        confirm = session.split('func confirm(byPointer: Bool) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertLess(confirm.index('if epoch == generation, phase == .working {'), confirm.index('armWait(since: clicked)'))
        self.assertEqual((1, 1), (session.count('armWait(since: handed)'), session.count('armWait(since: clicked)')))
        for name in ('private func settleAll()', 'private func finish('):
            self.assertIn('stopWait()', session.split(name, 1)[1].split('\n    }\n', 1)[0], name)
        render = source.split('private func render() {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('case .thinking: return session.waited.map { "확인 중 · \\($0)초 경과" } ?? "확인 중"', render)
        self.assertIn('case .working: return session.waited.map { "결과 대기 · \\($0)초 경과" } ?? "결과 확인 중"', render)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LivePanelRenderTests(unittest.TestCase):
    def test_render_all_states(self):
        self.check_render(None, COMPACT_WIDTH)

    def test_render_narrowest_width(self):
        # Same scenes, names and report; only the compact drawings are 360 wide.
        self.check_render(NARROWEST_WIDTH, NARROWEST_WIDTH)

    def check_render(self, flag, compact_width):
        with tempfile.TemporaryDirectory() as output:
            output = Path(output)
            code_, log = render(output, flag)
            if code_ == UNAVAILABLE:
                self.skipTest('no GUI session for headless AppKit drawing')
            self.assertEqual(0, code_, log)
            self.assertIn(f'live-panel-render-pass {2 * (len(SCENES) + len(COMPACT_SCENES))}', log)
            report = json.loads((output / 'report.json').read_text())
            self.assertEqual('prohibited', report['activation_policy'])
            self.assertEqual(0, report['visible_windows'])
            names = {(image['scene'], image['appearance'], image['compact']) for image in report['images']}
            self.assertEqual({(s, a, False) for s in SCENES for a in ('light', 'dark')}
                             | {(s, a, True) for s in COMPACT_SCENES for a in ('light', 'dark')}, names)
            for image in report['images']:
                self.assertEqual([], image['findings'], image['file'])
                # Vetoed and held voice scenes must never show a confirmation.
                self.assertEqual(image['scene'] in CARD_SCENES, image['card'], image['file'])
                self.assertEqual(image['scene'] in BUSY_SCENES, image['busy'], image['file'])
                # Working and every stop never borrow a success look.
                self.assertEqual(image['scene'] in SUCCESS_SCENES, image['tone'] == 'success', image['file'])
                # Suggestions only on a calm panel, and pressing them was checked in the harness.
                self.assertEqual(image['scene'] in SUGGESTION_SCENES, bool(image['suggestions']), image['file'])
                data = (output / image['file']).read_bytes()
                self.assertEqual(b'\x89PNG\r\n\x1a\n', data[:8])
                width, height = int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')
                self.assertEqual(compact_width if image['compact'] else 560, int(image['size'][0]), image['file'])
                suffix = '-compact-' if image['compact'] else '-'
                self.assertEqual(f"{image['scene']}{suffix}{image['appearance']}.png", image['file'])
                self.assertEqual(2 * int(image['size'][0]), width, image['file'])
                self.assertEqual(2 * int(image['size'][1]), height, image['file'])


def main(argv):
    parser = argparse.ArgumentParser(description='Render Haejo Live panel states offscreen into PNGs.')
    parser.add_argument('--output', required=True, help='new directory for PNGs and report.json')
    parser.add_argument('--compact-width', type=int, choices=(NARROWEST_WIDTH, COMPACT_WIDTH),
                        help=f'width of the compact drawings (default {COMPACT_WIDTH})')
    args = parser.parse_args(argv)
    output = Path(args.output).resolve()
    if output.exists():
        parser.error(f'{output} already exists; pass a new directory')
    if not (sys.platform == 'darwin' and SWIFTC):
        print('swiftc on macOS required', file=sys.stderr)
        return 2
    output.mkdir(parents=True)
    returncode, log = render(output, args.compact_width)
    print(log.strip())
    if returncode == UNAVAILABLE:
        print('no GUI session for headless AppKit drawing', file=sys.stderr)
    print(f'output: {output}')
    return returncode


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
