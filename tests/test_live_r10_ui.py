"""The Live footer hint measures each of its fixed lines once.

Source guards read setup/LiveController.swift. The Swift part below is built in a
temporary folder with a copy of it and the stubs of live_controller_check.swift.
The panel is never ordered on screen; every target and reply is synthetic.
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
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
STUB_END = '@MainActor func run()'
UNAVAILABLE = 3

COMPANION = r"""
extension LiveController {
    /// The real panel around an injected session. Never shown.
    func hintMount(_ session: LiveSession) {
        self.session = session
        session.onChange = { [weak self] in self?.render() }
        if panel == nil { _ = makePanel() }
        render()
    }
    func hintUse(_ width: CGFloat, key: Bool) {
        applyWidth(width)
        updateKeyHint(panelKey: key)
    }
    func hintForget() { hintWidths = [:] }
    func hintPoison() { for line in Array(hintWidths.keys) { hintWidths[line] = 10_000 } }
    var hintLines: Set<String> { Set(hintWidths.keys) }
    var hintText: String { keyHint.stringValue }
    /// Every kept width is what the label's own cell measures afresh.
    var hintWidthsExact: Bool {
        hintWidths.allSatisfy { line, width in
            guard let cell = keyHint.cell?.copy() as? NSCell else { return false }
            cell.stringValue = line
            return cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: 10_000, height: 10_000)).width == width
        }
    }
    /// What the person and VoiceOver get from the footer, and its layout.
    var hintSnapshot: [String] {
        panel?.contentView?.layoutSubtreeIfNeeded()
        return [keyHint.stringValue, "\(keyHint.frame)", "\(keyHint.preferredMaxLayoutWidth)",
                "\(agentButton.frame)", "\(agentButton.image != nil)", agentButton.title,
                stopButton.toolTip ?? "", stopButton.accessibilityHelp() ?? "", cardCancel.toolTip ?? "",
                "\(panel?.contentView?.fittingSize.height ?? 0)"]
    }
}
"""

MAIN = r"""
@MainActor func hintPanel(hook: Bool = true) -> (Harness, LiveController) {
    let h = Harness()
    // A pid no process can have, so no real app's icon or state is read.
    h.target = .success(LiveTarget(bundle: "com.example.Sheet", pid: pid_t(Int32.max), windowID: 77,
                                   frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "사용자표식"))
    let c = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
    if hook { c.onAgentRequest = { _ in } }
    c.deferReview = { _ in }
    c.hintMount(h.session)
    return (h, c)
}

@MainActor func hintChecks() {
    let states: [(name: String, build: @MainActor (Harness) -> Void, holds: @MainActor (LiveSession) -> Bool)] = [
        ("no target", { h in h.target = .failure(.covered); h.session.pin() }, { $0.target == nil }),
        ("idle", { h in h.session.pin() }, { $0.phase == .idle && $0.target != nil }),
        ("listening", { h in
            h.session.pin(); h.session.pressBegan()
            h.speech.receive?(.listening); h.speech.receive?(.partial("사용자표식 문장"))
        }, { $0.phase == .listening }),
        ("card", { h in h.card() }, { $0.phase == .confirming }),
        ("working", { h in h.sent() }, { $0.phase == .working }),
        ("unverified", { h in h.sent(); h.channel.reply(reply("unknown")) }, { $0.unresolvedNotice != nil }),
    ]
    var lines = Set<String>()
    for state in states {
        let (h, c) = hintPanel()
        state.build(h)
        check(state.holds(h.session), "\(state.name): state reached")
        for width in [560, 400, 360] as [CGFloat] {
            for key in [false, true] {
                let tag = "\(state.name) \(Int(width)) key \(key)"
                c.hintForget()
                c.hintUse(width, key: key)
                let cold = c.hintSnapshot
                check(!c.hintLines.isEmpty, "\(tag): measured")
                check(c.hintWidthsExact, "\(tag): exact widths")
                c.hintUse(width, key: !key)
                let known = c.hintLines
                c.hintUse(width, key: key)
                check(c.hintSnapshot == cold, "\(tag): kept widths change nothing: \(c.hintSnapshot) vs \(cold)")
                check(c.hintLines == known, "\(tag): nothing new measured")
                lines.formUnion(known)
            }
        }
        c.close()
    }
    check(lines.count <= 48, "a small fixed set of lines: \(lines.count)")
    check(!lines.contains { $0.contains("사용자표식") }, "no caption or target name kept")

    // The kept widths are the ones used: wrong ones pick the last line.
    do {
        let (h, c) = hintPanel()
        h.session.pin()
        c.hintForget()
        c.hintUse(560, key: false)
        let right = c.hintText
        // A pass can stop at the first fitting line. Fill and poison each fallback too.
        for _ in 0..<5 {
            c.hintPoison()
            c.hintUse(560, key: false)
        }
        check(c.hintText == "지우기로 패널을 비워요" && c.hintText != right, "kept widths decide: \(c.hintText)")
        c.hintForget()
        c.hintUse(560, key: false)
        check(c.hintText == right, "measured afresh: \(c.hintText)")
        c.close()
    }
    // Without the agent hook nothing is measured at all.
    do {
        let (h, c) = hintPanel(hook: false)
        h.session.pin()
        c.hintUse(360, key: true)
        check(c.hintLines.isEmpty, "no measuring without the agent button")
        c.close()
    }
}

@MainActor func hintRun() -> Int32 {
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)
    hintChecks()
    check(!app.windows.contains(where: \.isVisible), "no window became visible")
    if failures == 0 { print("live-r10-ui-pass") } else { print("\(failures) failures") }
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { hintRun() })
"""


def body(source, head):
    return source.split(head, 1)[1].split('\n    }\n', 1)[0]


class HintWidthSourceTests(unittest.TestCase):
    def test_measured_in_one_place_only(self):
        source = re.sub(r'//[^\n]*', '', CONTROLLER.read_text())
        self.assertEqual(1, source.count('cellSize(forBounds:'))
        width = body(source, 'private func hintWidth(_ line: String) -> CGFloat {')
        self.assertLess(width.index('if let known = hintWidths[line] { return known }'), width.index('.copy()'))
        fit = body(source, 'private func fitKeyHint(_ shorter: [String], widen: Bool = false) {')
        self.assertNotIn('.copy()', fit)
        # Only the footer's own fixed lines are ever measured and kept.
        self.assertEqual(2, fit.count('hintWidth(line)'))
        self.assertEqual(2, source.count('hintWidth(line)'))
        self.assertEqual(1, source.count('hintWidths[line] = '))


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class HintWidthRunTests(unittest.TestCase):
    def test_kept_widths_change_nothing_shown(self):
        stubs = STUBS.read_text()
        self.assertIn(STUB_END, stubs)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'LiveController.swift').write_text(CONTROLLER.read_text() + '\n' + COMPANION)
            (folder / 'main.swift').write_text(stubs.split(STUB_END, 1)[0] + '\n' + MAIN)
            shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
            binary = folder / 'check'
            built = subprocess.run([SWIFTC, '-swift-version', '6', 'RuntimeStatus.swift', 'LiveController.swift',
                                    'main.swift', '-o', str(binary)],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=folder,
                                    stdin=subprocess.DEVNULL)
        output = result.stdout + result.stderr
        if result.returncode == UNAVAILABLE and 'appkit-unavailable' in output:
            self.skipTest('needs a logged-in GUI session for AppKit views')
        self.assertEqual(0, result.returncode, output)
        self.assertIn('live-r10-ui-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
