"""Check first-run controller state in the existing offscreen AppKit fixture."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform=='darwin', 'AppKit required')
class FirstRunGUIStateTests(unittest.TestCase):
    def test_ready_opening_handoff_and_expiry_control_the_real_button(self):
        source=(ROOT/'setup/main.swift').read_text()
        anchor='        if CommandLine.arguments.contains("--pressed") { connectButton.isHighlighted = true }'
        self.assertEqual(1,source.count(anchor))
        fixture=r'''
        // Test-only fixture injection: render real controls, never launch Terminal.
        state.screen = false
        detectedAgents = []
        render()
        assert(firstRunTitle.stringValue == "첫 작업")
        known = false
        render()
        assert(firstRunHint.stringValue.contains("‘상태 새로고침’"))
        assert(!startFirstRunButton.isEnabled)
        known = true
        state.accessibility = false
        render()
        assert(firstRunHint.stringValue.contains("앱 조작 권한을 허용"))
        assert(!startFirstRunButton.isEnabled)
        state.accessibility = true
        connection = .missing
        render()
        assert(firstRunHint.stringValue.contains("‘에이전트에 연결’"))
        assert(!startFirstRunButton.isEnabled)
        connection = .other
        render()
        assert(firstRunHint.stringValue.contains("‘이 버전으로 연결’"))
        connection = .conflict
        render()
        assert(firstRunHint.stringValue.contains("‘충돌 위치 보기’"))
        connection = .current
        checkInFlight = true
        render()
        assert(firstRunHint.stringValue.contains("권한을 확인하는 중"))
        checkInFlight = false
        render()
        assert(firstRunLaunchControls.isHidden && !exampleButton.isHidden && exampleButton.isEnabled)
        assert(firstRunHint.stringValue.contains("첫 요청을 복사해"))
        assert(firstRunHint.stringValue.contains("찾지 못했어요") && firstRunHint.stringValue.contains("먼저 설치"))
        assert(connectionInfo.stringValue.contains("준비했어요") && !connectionInfo.stringValue.contains("연결 완료"))
        assert(!agentGuideButton.isHidden && agentGuideButton.isEnabled)
        contentStack.layoutSubtreeIfNeeded()
        assert(firstRunHint.frame.height + 1 >= firstRunHint.fittingSize.height)
        assert(agentGuideButton.frame.width + 1 >= agentGuideButton.fittingSize.width)
        testAgentGuideOpens = false
        agentGuideButton.performClick(nil)
        assert(message.stringValue.contains(agentGuideURL.absoluteString), "A guide that cannot open must name its address")
        message.stringValue = ""
        if let i = CommandLine.arguments.firstIndex(of:"--no-agent-shot") {
            contentStack.layoutSubtreeIfNeeded()
            let rep = contentStack.bitmapImageRepForCachingDisplay(in:contentStack.bounds)!
            contentStack.cacheDisplay(in:contentStack.bounds, to:rep)
            try! rep.representation(using:.png, properties:[:])!.write(to:URL(fileURLWithPath:CommandLine.arguments[i+1]))
        }
        detectedAgents = [FirstRunAgent(name:"Codex", executable:URL(fileURLWithPath:"/usr/bin/false"))]
        render()
        assert(!firstRunLaunchControls.isHidden && startFirstRunButton.isEnabled)
        assert(agentGuideButton.isHidden)
        assert(connectionInfo.stringValue.contains("연결 완료"))
        assert(firstRunHint.stringValue.contains("TextEdit"))
        assert(allowFirstTaskAppButton.isHidden)
        // macOS 27.3: allowed, but not for the first task's app. Ask First
        // still works from here, so starting stays possible.
        state.firstTaskAppRefused = true
        message.stringValue = Self.connectedBeforeGrant
        render(); contentStack.layoutSubtreeIfNeeded()
        assert(badge.stringValue == "TextEdit 권한 확인 필요")
        assert(!allowFirstTaskAppButton.isHidden && allowFirstTaskAppButton.isEnabled)
        assert(startFirstRunButton.isHidden && !startFirstRunButton.isEnabled)
        assert(!askFirstButton.isHidden && askFirstButton.isEnabled)
        assert(firstRunHint.stringValue.contains(askFirstButton.title))
        assert(askFirstButton.frame.width + 1 >= askFirstButton.fittingSize.width)
        startFirstRun() // stale action from before the per-app receipt
        assert(testTerminalOpenCount == 0)
        allowFirstTaskAppButton.performClick(nil)
        assert(testSettingsOpens == 1 && testTerminalOpenCount == 0)
        checkInFlight = true
        render()
        assert(!askFirstButton.isEnabled && !allowFirstTaskAppButton.isEnabled)
        checkInFlight = false
        render(); contentStack.layoutSubtreeIfNeeded()
        assert(message.isHidden, "Still says to turn on a permission that is on")
        assert(firstRunHint.stringValue.contains(allowFirstTaskAppButton.title))
        assert(allowFirstTaskAppButton.frame.width + 1 >= allowFirstTaskAppButton.fittingSize.width)
        assert(firstRunHint.frame.height + 1 >= firstRunHint.fittingSize.height)
        if let i = CommandLine.arguments.firstIndex(of:"--no-agent-shot") {
            let rep = contentStack.bitmapImageRepForCachingDisplay(in:contentStack.bounds)!
            contentStack.cacheDisplay(in:contentStack.bounds, to:rep)
            try! rep.representation(using:.png, properties:[:])!.write(to:URL(fileURLWithPath:CommandLine.arguments[i+1] + ".refused.png"))
        }
        askFirstButton.performClick(nil)
        assert(testTerminalOpenCount == 1 && testSettingsOpens == 1)
        startWithAskFirst()
        assert(testTerminalOpenCount == 1, "Starting twice opened two sessions")
        startingFirstRun = false
        testTerminalOpenCount = 0
        state.firstTaskAppRefused = false
        render()
        assert(askFirstButton.isHidden && !askFirstButton.isEnabled)
        assert(!startFirstRunButton.isHidden && startFirstRunButton.isEnabled)
        assert(badge.stringValue == "기본 작업 준비 완료")
        startWithAskFirst()
        assert(testTerminalOpenCount == 0)
        // A connection failure stays while it is true and goes once it is not.
        connection = .missing
        message.stringValue = "failed"; shownConnectionFailure = ("failed", .missing)
        render()
        assert(message.stringValue == "failed" && !message.isHidden)
        connection = .current
        render()
        assert(message.isHidden, "Still says the connection failed after it was made")
        render()
        assert(allowFirstTaskAppButton.isHidden)
        let pending = directory.appendingPathComponent("owned-launch.command")
        try! Data().write(to:pending)
        firstRunStartedAt=Date(); firstRunLauncher=pending
        render()
        assert(!startFirstRunButton.isEnabled)
        assert(firstRunHint.stringValue.contains("전달하는 중"))
        startFirstRun()
        assert(testTerminalOpenCount == 0, "Opening hold allowed another launch")
        try! FileManager.default.removeItem(at:pending)
        render()
        assert(!startFirstRunButton.isEnabled)
        assert(firstRunHint.stringValue.contains("전달했어요"))
        startFirstRun()
        assert(testTerminalOpenCount == 0, "Handed-off hold allowed another launch")
        contentStack.layoutSubtreeIfNeeded()
        assert(firstRunHint.frame.height + 1 >= firstRunHint.fittingSize.height)
        try! Data().write(to:pending)
        firstRunStartedAt=Date(timeIntervalSinceNow: -firstRunHold-1)
        tickFirstRun()
        assert(startFirstRunButton.isEnabled)
        assert(firstRunStartedAt == nil && firstRunLauncher == nil)
        assert(!FileManager.default.fileExists(atPath:pending.path))
        // 27.3 takes no dropped app in either list; older screens still do.
        let guide = AccessoryPanel(helper:URL(fileURLWithPath:"/Applications/Haejo.app"))
        for permission in Permission.allCases {
            guide.show(for:permission,app:URL(fileURLWithPath:"/Applications/Haejo.app"),perApp:true)
            assert(!guide.icon.draggable && guide.source.stringValue.contains("+를 누르"))
            assert(!guide.fallback.stringValue.contains("끌어다") && guide.fallback.stringValue.contains("추가"))
            guide.show(for:permission,app:URL(fileURLWithPath:"/Applications/Haejo.app"),perApp:false)
            assert(guide.icon.draggable && guide.source.stringValue.contains("끌어오세요"))
        }
        try! Data("{\"ready\":true,\"opening\":true,\"handoff\":true,\"expiry\":true}\n".utf8)
            .write(to:directory.appendingPathComponent("first-run-state-check.json"))
'''
        with tempfile.TemporaryDirectory(prefix='haejo-first-run-gui-') as temporary:
            folder=Path(temporary)
            # Replace only the external Terminal call in the private test copy.
            # A broken guard fails the counter assertion without starting a CLI.
            external='NSWorkspace.shared.open([command],'
            self.assertEqual(1,source.count(external))
            stub=r'''var testTerminalOpenCount = 0
var testSettingsOpens = 0
func testOpenSettings() -> Bool { testSettingsOpens += 1; return true }
var testAgentGuideOpens = true
func testTerminalOpen(_ urls:[URL], withApplicationAt app:URL,
                      configuration:NSWorkspace.OpenConfiguration,
                      completionHandler:(Any?,Error?)->Void) {
    testTerminalOpenCount += 1
    for url in urls { try? FileManager.default.removeItem(at:url) }
    completionHandler(nil,NSError(domain:"test-terminal-disabled",code:1))
}
'''
            instrumented=source.replace(external,'testTerminalOpen([command],')
            # Even a regression in the launch guards must use the test folder.
            home='fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Haejo/First Run", isDirectory: true)'
            self.assertEqual(1,instrumented.count(home))
            instrumented=instrumented.replace(home,'URL(fileURLWithPath:CommandLine.arguments[2]).appendingPathComponent("fixture")')
            discovery=instrumented.split('        detectedAgents = firstRunAgents(',1)[1].split('        agentPicker.removeAllItems()',1)[0]
            instrumented=instrumented.replace('        detectedAgents = firstRunAgents('+discovery,
                '        detectedAgents = [FirstRunAgent(name:"Codex", executable:URL(fileURLWithPath:"/usr/bin/false"))]\n')
            settings='NSWorkspace.shared.open(Permission.control.settingsURL)'
            self.assertEqual(1,instrumented.count(settings))
            instrumented=instrumented.replace(settings,'testOpenSettings()')
            opener='NSWorkspace.shared.open(agentGuideURL)'
            self.assertEqual(1,instrumented.count(opener))
            instrumented=instrumented.replace(opener,'testAgentGuideOpens')
            instrumented=instrumented.replace('final class Setup:',stub+'final class Setup:')
            (folder/'main.swift').write_text(instrumented.replace(anchor,fixture+'\n'+anchor))
            (folder/'PermissionState.swift').write_bytes((ROOT/'setup/PermissionState.swift').read_bytes())
            (folder/'ActivityCenter.swift').write_bytes((ROOT/'setup/ActivityCenter.swift').read_bytes())
            binary=folder/'HaejoSetup'
            built=subprocess.run(['swiftc','main.swift','PermissionState.swift','ActivityCenter.swift',str(ROOT/'setup/ApprovalCenter.swift'),str(ROOT/'RuntimeStatus.swift'),'-o',str(binary)],cwd=folder,
                                 capture_output=True,text=True,timeout=180)
            self.assertEqual(0,built.returncode,built.stderr)
            output=folder/'snapshot'
            rendered=subprocess.run([str(binary),'--snapshot',str(output),'--standalone','--granted','control,screen',
                                     '--connected','--brand-assets',str(ROOT/'docs/assets')],
                                    capture_output=True,text=True,timeout=45)
            self.assertEqual(0,rendered.returncode,rendered.stderr)
            self.assertEqual({'ready':True,'opening':True,'handoff':True,'expiry':True},
                             json.loads((output/'first-run-state-check.json').read_text()))
            self.assertTrue((output/'setup.png').is_file())
            # Both kinds of pane for both grants: the list that takes a drop, and
            # macOS 27.3's +. The renderer refuses clipped or off-screen guide text.
            for waiting,pane in (('control','list'),('control','per-app'),('screen','list'),('screen','per-app')):
                for extra in ([],['--show-help']):
                    with self.subTest(waiting=waiting,pane=pane,extra=extra):
                        shot=folder/f'guide-{waiting}-{pane}-{len(extra)}'
                        guide=subprocess.run([str(binary),'--snapshot',str(shot),'--standalone','--waiting',waiting,
                                              *(['--granted','control'] if waiting=='screen' else []),
                                              '--control-pane',pane,'--compact','--brand-assets',str(ROOT/'docs/assets'),*extra],
                                             capture_output=True,text=True,timeout=45)
                        self.assertEqual(0,guide.returncode,guide.stderr)
                        self.assertTrue((shot/'panel.png').is_file())
