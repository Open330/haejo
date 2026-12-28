"""Exercise setup resize, guide dismissal and focus using real offscreen AppKit."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'darwin', 'AppKit required')
class SetupWindowLifecycleTests(unittest.TestCase):
    def test_refresh_reopen_and_close_preserve_user_window_and_keyboard_focus(self):
        source = (ROOT/'setup/main.swift').read_text()
        anchor = '        if CommandLine.arguments.contains("--pressed") { connectButton.isHighlighted = true }'
        self.assertEqual(1, source.count(anchor))
        fixture = r'''
        let original = window.frame
        let savedHelper = helper
        helper = directory.appendingPathComponent("not-installed/Haejo Helper.app")
        // Readiness, transient errors, long text and repeated checks must not
        // resize/reposition a window the person already chose.
        for index in 0..<12 {
            known = index % 3 != 0
            state.accessibility = index % 2 == 0
            state.screen = index % 4 == 0
            checkInFlight = index % 2 == 1
            notice = index % 3 == 0 ? String(repeating: "상태 확인을 다시 시도해 주세요. ", count: 8) : nil
            permissionDetails = index % 2 == 0
            render()
            assert(window.frame == original, "Permission refresh moved/resized the user's window")
        }
        // App control and connection determine readiness. Screen capture has
        // its own card below the first task, even when it is not granted.
        notice = nil; permissionDetails = false; watch = nil; checkInFlight = false
        let controlRow = rows.first { $0.permission == .control }!
        let screenRow = rows.first { $0.permission == .screen }!
        let firstTaskPosition = contentStack.arrangedSubviews.firstIndex { $0 === firstRunSection }!
        let screenPosition = contentStack.arrangedSubviews.firstIndex { $0 === screenRow }!
        assert(firstTaskPosition < screenPosition)
        for control in [false, true] {
            for screen in [false, true] {
                for connected in [false, true] {
                    known = true; state.accessibility = control; state.screen = screen
                    connection = connected ? .current : .missing
                    render()
                    let ready = control && connected
                    assert(controlRow.isHidden == control && !screenRow.isHidden)
                    assert(screenRow.action.isHidden == screen)
                    assert(permissionDetailsButton.isHidden == !control)
                    assert(permissionTitle.stringValue.contains("허용됨") == control)
                    assert((badge.stringValue == "기본 작업 준비 완료") == ready)
                    assert(firstRunTitle.stringValue == "첫 작업")
                    assert(startFirstRunButton.isEnabled == (ready && !detectedAgents.isEmpty))
                }
                known = false; render()
                assert(!controlRow.isHidden && !screenRow.isHidden)
                assert(firstRunTitle.stringValue == "첫 작업")
            }
        }
        known = true; state.accessibility = true; state.screen = false
        connection = .current
        readDesktopSession = { .locked }
        render()
        assert(permissionTitle.stringValue.contains("허용됨"))
        assert(badge.stringValue == "화면 잠김 · 작업 대기")
        assert(firstRunHint.stringValue.contains("잠금") && !startFirstRunButton.isEnabled)
        readDesktopSession = { .unavailable }
        render()
        assert(badge.stringValue == "화면 세션 확인 필요" && !startFirstRunButton.isEnabled)
        readDesktopSession = { .available }
        render()
        assert(badge.stringValue == "기본 작업 준비 완료")
        assert(DesktopSession(nil) == .unavailable)
        let console: [String: Any] = ["kCGSSessionOnConsoleKey": true, "kCGSessionLoginDoneKey": true]
        assert(DesktopSession(console) == .available)
        assert(DesktopSession(console.merging(["CGSSessionScreenIsLocked": true]) { _, new in new }) == .locked)
        assert(DesktopSession(console.merging(["CGSSessionScreenIsLocked": 1]) { _, new in new }) == .unavailable)
        permissionDetails = true; render()
        assert(!controlRow.isHidden && !screenRow.isHidden)
        permissionDetails = false
        watch = PermissionWatch(permission: .screen, started: Date())
        render()
        assert(!screenStatus.isHidden && screenRow.action.title == "설정 다시 열기")
        watch = nil
        // The actual panel must be unable to steal keyboard focus from an
        // authentication window, including when the drag icon is clicked.
        assert(!panel.canBecomeKey && !panel.canBecomeMain)
        assert(panel.becomesKeyOnlyIfNeeded)
        let password = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 120, height: 24))
        window.contentView!.addSubview(password)
        assert(window.makeFirstResponder(password))
        assert(window.firstResponder != nil)
        panel.makeKey()
        assert(!panel.isKeyWindow)
        assert(window.firstResponder === password.currentEditor() || window.firstResponder === password)
        password.removeFromSuperview()
        // Timers are real, but fire only inside this offscreen fixture. A
        // close notification must cancel them before any next placement tick.
        func armGuide() {
            permissionGuideID = UUID()
            watch = PermissionWatch(permission: .control, started: Date())
            watchTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in }
            placeTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in }
        }
        armGuide()
        let oldWatch = watchTimer!, oldPlace = placeTimer!
        panel.performClose(nil)
        assert(permissionGuideID == nil && watch == nil)
        assert(watchTimer == nil && placeTimer == nil)
        assert(!oldWatch.isValid && !oldPlace.isValid)
        // An already queued tick and many explicit reopens cannot resurrect
        // a dismissed guide. Replace only external window activation below.
        testSettingsFrontmost = true
        let beforeDismissedOrders = testPanelOrders
        for _ in 0..<20 { placeAccessory(); reopen() }
        assert(testPanelOrders == beforeDismissedOrders)
        assert(permissionGuideID == nil && watch == nil && !panel.isVisible)
        assert(window.frame == original)
        // Authentication/another app in front pauses an active guide without
        // cancelling the person's explicit permission-setup intent.
        armGuide()
        testSettingsFrontmost = false
        let readsBeforeAuthentication = testSettingsReads, ordersBeforeAuthentication = testPanelOrders
        placeAccessory()
        assert(testSettingsReads == readsBeforeAuthentication && testPanelOrders == ordersBeforeAuthentication)
        assert(permissionGuideID != nil && !panel.isVisible)
        testSettingsFrontmost = true
        placeAccessory()
        assert(testSettingsReads == readsBeforeAuthentication + 1 && testPanelOrders == ordersBeforeAuthentication + 1)
        window.performClose(nil)
        assert(permissionGuideID == nil && watchTimer == nil && placeTimer == nil)
        assert(!applicationShouldTerminateAfterLastWindowClosed(NSApp))
        // A grant the watch sees closes the guide at once and brings setup
        // back in front of System Settings, once per grant.
        func guideClosed() -> Bool {
            permissionGuideID == nil && watch == nil && watchTimer == nil && placeTimer == nil && !panel.isVisible
        }
        armGuide(); state.accessibility = true
        var returns = testReturns
        endWatch(granted: true)
        assert(guideClosed() && testReturns == returns + 1, "Grant did not return to setup")
        // The same through a receipt read from the helper.
        let receiptFolder = directory.appendingPathComponent("receipt")
        let receipt = Data(#"{"accessibility_trusted":true,"screen_capture_preflight":false,"bundle_id":"open330.haejo.helper","pid":1}"#.utf8)
        armGuide(); state = SetupState(); reportDirectory = receiptFolder; returns = testReturns
        finishCheck(receipt, receiptFolder)
        assert(known && state.accessibility && guideClosed() && testReturns == returns + 1)
        // The per-app pane (macOS 27.3) grants while its sheet still has steps
        // left: setup waits for the sheet, then returns once.
        perAppControl = true
        armGuide(); state = SetupState(); reportDirectory = receiptFolder; returns = testReturns
        settingsDialogFrames = [CGRect(x: 0, y: 0, width: 459, height: 342)]
        finishCheck(receipt, receiptFolder)
        assert(watch != nil && permissionGuideID != nil && testReturns == returns, "Came back over the open sheet")
        assert(panel.state.stringValue.contains("완료"))
        // Slow steps (a second password prompt) do not end the wait.
        watch = PermissionWatch(permission: .control, started: Date(timeIntervalSinceNow: -PermissionWatch.longest))
        reportDirectory = receiptFolder; finishCheck(receipt, receiptFolder)
        assert(watch != nil && testReturns == returns, "The time limit came back over the open sheet")
        // A dialog under the guide hides it; one beside it does not.
        panel.setFrameOrigin(.zero); guideMovedByPerson = true
        let ordersBesideSheet = testPanelOrders
        placeAccessory()
        assert(testPanelOrders == ordersBesideSheet, "The guide covered a dialog")
        settingsDialogFrames = [CGRect(x: 3000, y: 0, width: 459, height: 342)]
        placeAccessory()
        assert(testPanelOrders == ordersBesideSheet + 1, "The guide left while its steps go on")
        guideMovedByPerson = false
        settingsDialogFrames = []; reportDirectory = receiptFolder; finishCheck(receipt, receiptFolder)
        assert(guideClosed() && testReturns == returns + 1)
        // The same through the watch timer itself, well past both limits.
        let sheet = [CGRect(x: 3000, y: 0, width: 459, height: 342)]
        func armTimer(granted: Bool, age: TimeInterval) {
            armGuide(); watchTimer?.invalidate()
            state = SetupState(); state.accessibility = granted
            watch = PermissionWatch(permission: .control, started: Date(timeIntervalSinceNow: -age))
            startWatchTimer()
        }
        settingsDialogFrames = sheet; returns = testReturns
        armTimer(granted: true, age: PermissionWatch.longest + 60)
        watchTimer!.fire()
        assert(watch != nil && testReturns == returns, "A watch tick came back over the open sheet")
        // Later ticks leave the guide where the person scrolled it.
        let reviewScreen = panel.reviewScreen
        panel.reviewScreen = CGRect(x: 0, y: 0, width: 1024, height: 360); panel.fitContent()
        let clip = panel.scroll.contentView
        clip.scroll(to: NSPoint(x: 0, y: 60))
        let scrolled = clip.bounds.origin.y
        assert(scrolled > 0, "The compact guide did not scroll")
        watchTimer!.fire(); watchTimer!.fire()
        assert(clip.bounds.origin.y == scrolled, "A watch tick scrolled the guide back")
        panel.reviewScreen = reviewScreen
        // Closing the sheet asks the helper once more; its answer decides.
        let installedHelper = helper
        helper = directory.appendingPathComponent("not-installed/Haejo Helper.app")
        settingsDialogFrames = []; checkInFlight = true; watchTimer!.fire()
        assert(watch != nil && sheetWasOpen, "An answer from before the sheet closed ended the wait")
        checkInFlight = false; watchTimer!.fire()
        assert(watch != nil && testReturns == returns && !state.accessibility, "Closing the sheet kept an old answer")
        checkInFlight = true; watchTimer!.fire()
        assert(watch != nil && permissionGuideID != nil, "Time ran out while the last check was running")
        reportDirectory = receiptFolder; finishCheck(receipt, receiptFolder)
        assert(guideClosed() && testReturns == returns + 1, "Closing the sheet did not return to setup")
        // Not granted yet: someone still in System Settings keeps the guide
        // past the usual limit, with or without a sheet, but not forever.
        testSettingsFrontmost = true; returns = testReturns
        armTimer(granted: false, age: PermissionWatch.limit + 1)
        watchTimer!.fire()
        assert(watch != nil && permissionGuideID != nil, "The guide left someone still reading its steps")
        armTimer(granted: false, age: PermissionWatch.longest + 1)
        watchTimer!.fire()
        assert(guideClosed() && testReturns == returns, "Settings left in front keeps the wait forever")
        // Somewhere else, the usual limit still ends it.
        testSettingsFrontmost = false
        armTimer(granted: false, age: PermissionWatch.limit + 1)
        watchTimer!.fire()
        assert(guideClosed() && testReturns == returns, "The usual limit no longer ends the wait")
        settingsDialogFrames = sheet
        armTimer(granted: false, age: PermissionWatch.limit + 1)
        watchTimer!.fire()
        assert(watch != nil && permissionGuideID != nil, "The guide left the open sheet at the usual limit")
        settingsDialogFrames = []; watchTimer!.fire()
        assert(watch != nil, "The sheet closed without a last look")
        watchTimer!.fire()
        assert(watch != nil && permissionGuideID != nil, "A sheet closed late took the guide with it")
        settingsDialogFrames = sheet
        armTimer(granted: false, age: PermissionWatch.longest + 1)
        watchTimer!.fire()
        assert(guideClosed() && testReturns == returns, "The wait for a sheet never ends")
        settingsDialogFrames = []; helper = installedHelper; notice = nil; testSettingsFrontmost = true
        perAppControl = false; returns = testReturns - 1
        // No watch (a background launch, a refresh, a closed setup window):
        // the same receipt changes the rows and leaves focus where it is.
        reportDirectory = receiptFolder; finishCheck(receipt, receiptFolder)
        endWatch(granted: true)
        assert(testReturns == returns + 1, "A grant without a watch took focus")
        // (The window closed above; deliver its close notification directly.)
        func closeSetup() { windowWillClose(Notification(name: NSWindow.willCloseNotification, object: window)) }
        armGuide(); closeSetup()
        reportDirectory = receiptFolder; finishCheck(receipt, receiptFolder)
        assert(testReturns == returns + 1, "A grant after closing setup took focus")
        // A wait that runs out stays where the person is.
        armGuide(); state = SetupState(); endWatch(granted: false)
        assert(guideClosed() && notice != nil && testReturns == returns + 1)
        assert(launchSurface(background: true, resuming: false, connected: false) == .none)
        assert(launchSurface(background: true, resuming: true, connected: true) == .none)
        assert(launchSurface(background: false, resuming: false, connected: true) == .workspace)
        assert(launchSurface(background: false, resuming: true, connected: true) == .setup)
        assert(launchSurface(background: false, resuming: false, connected: false) == .setup)
        // macOS quits the app for a screen capture change. A stand-in process
        // and opener run the real relauncher; nothing opens on this Mac.
        let opened = directory.appendingPathComponent("opened.log")
        let opener = directory.appendingPathComponent("opener.sh")
        try! Data("#!/bin/sh\necho \"$1\" >> '\(opened.path)'\n".utf8).write(to: opener)
        try! FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: opener.path)
        func standIn() -> Process {
            let process = Process(); process.executableURL = URL(fileURLWithPath: "/bin/sleep")
            process.arguments = ["120"]; try! process.run(); return process
        }
        func end(_ process: Process) { process.terminate(); process.waitUntilExit() }
        func opens() -> [String] { ((try? String(contentsOf: opened, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init) }
        func settle(_ seconds: TimeInterval) { RunLoop.current.run(until: Date(timeIntervalSinceNow: seconds)) }
        var running = standIn()
        assert(resume.arm(pid: running.processIdentifier, app: setupApp, opener: opener.path))
        assert(!resume.arm(pid: running.processIdentifier, app: setupApp, opener: opener.path), "Armed twice")
        settle(2)
        assert(opens().isEmpty, "Reopened an app that was still running")
        end(running); settle(3.5)
        assert(opens() == [setupApp.path], "Quit by macOS was not reopened exactly once: \(opens())")
        // The new launch takes the marker over and shows setup, once.
        assert(resume.consume(pid: getpid()) && !resume.consume(pid: getpid()))
        // macOS reopened Haejo itself before the relauncher looked.
        running = standIn()
        assert(resume.arm(pid: running.processIdentifier, app: setupApp, opener: opener.path))
        end(running)
        assert(resume.consume(pid: getpid()))
        settle(3)
        assert(opens().count == 1, "Reopened beside the launch macOS made")
        // Quit from Haejo's menu, a closed setup window and a wait that ran
        // out all stay quit; a Dock reopen leaves this process's marker alone.
        assert(resume.arm(pid: getpid(), app: setupApp, opener: opener.path))
        reopen()
        assert(resume.owner == String(getpid()))
        quit()
        assert(testQuits == 1 && resume.owner == nil)
        assert(resume.arm(pid: getpid(), app: setupApp, opener: opener.path))
        armGuide(); closeSetup()
        assert(resume.owner == nil)
        assert(resume.arm(pid: getpid(), app: setupApp, opener: opener.path))
        armGuide(); endWatch(granted: false)
        assert(resume.owner == nil)
        running = standIn()
        assert(resume.arm(pid: running.processIdentifier, app: setupApp, opener: opener.path))
        resume.disarm(pid: running.processIdentifier)
        end(running); settle(3)
        assert(opens().count == 1, "Reopened after the person quit")
        // The longest wait, and the minute after its grant, still come back;
        // pressing the button again starts that time over.
        running = standIn()
        assert(resume.arm(pid: running.processIdentifier, app: setupApp, opener: opener.path))
        try! FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSinceNow: -SetupResume.life - 1)], ofItemAtPath: resume.marker.path)
        assert(!resume.arm(pid: running.processIdentifier, app: setupApp, opener: opener.path), "Armed twice")
        end(running)
        assert(resume.consume(pid: getpid(), now: Date(timeIntervalSinceNow: PermissionWatch.longest + 60)), "The marker ran out before the wait")
        // A marker left by an earlier session starts nothing.
        try! Data("1".utf8).write(to: resume.marker)
        assert(!resume.consume(pid: getpid(), now: Date(timeIntervalSinceNow: SetupResume.life + 1)))
        assert(resume.owner == nil)
        helper = savedHelper
        known = true; state.accessibility = true; state.screen = true
        notice = nil; checkInFlight = false; permissionDetails = false
        render()
        // Existing menu follows all current runs and clears crashes/timeouts.
        runtimeMenuTitle = NSMenuItem(title:"",action:nil,keyEquivalent:"")
        runtimeStop = NSMenuItem(title:"중단",action:nil,keyEquivalent:"")
        let runID = UUID().uuidString
        let run = HaejoRuntimeStatus.Run(["schema":1,"uid":getuid(),"pid":getpid(),
            "id":runID,"target":"Fixture","active":true,"stopped":false])!
        runtimeRuns[runID] = (run,Date()); updateRuntimeMenu()
        assert(runtimeMenuTitle!.title.contains("Fixture") && runtimeStop!.isEnabled)
        let stoppedRun = HaejoRuntimeStatus.Run(["schema":1,"uid":getuid(),"pid":getpid(),
            "id":runID,"target":"Fixture","active":true,"stopped":true])!
        runtimeRuns[runID] = (stoppedRun,Date()); updateRuntimeMenu()
        assert(runtimeMenuTitle!.title.contains("중단됨") && !runtimeStop!.isEnabled)
        runtimeRuns[runID] = (run,Date(timeIntervalSinceNow:-5)); updateRuntimeMenu()
        assert(runtimeRuns.isEmpty && !runtimeStop!.isEnabled)
        assert(runtimeMenuTitle!.title == "진행 중인 작업 없음")
        // Exercise the actual embedded permission view in the compact workspace.
        let integrated = Setup()
        integrated.root = root
        integrated.helper = helper
        integrated.resume = resume
        integrated.build()
        assert(integrated.window == nil, "Preparing permissions built a second window")
        let workspace = integrated.workspace()
        workspace.onPermissionsSelected = nil
        assert(integrated.window === workspace.window)
        let compactSize = NSSize(width:900,height:600)
        workspace.window!.setContentSize(compactSize)
        for section: ActivityCenter.SettingsSection in [.permissions, .vault, .general] {
            workspace.selectSettingsSection(section)
            workspace.window!.contentView!.layoutSubtreeIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.04))
            assert(workspace.window!.contentView!.bounds.size == compactSize,
                   "Switching to \(section) resized the workspace to \(workspace.window!.contentView!.bounds.size)")
        }
        workspace.selectSettingsSection(.permissions)
        workspace.window!.contentView!.layoutSubtreeIfNeeded()
        integrated.scrollView.tile()
        assert(integrated.scrollView.window === workspace.window)
        assert(integrated.scrollView.contentSize.width >= integrated.contentStack.frame.width,
               "Permissions content is clipped horizontally at the minimum window size")
        let wideSize = NSSize(width:1060,height:700)
        workspace.window!.setContentSize(wideSize)
        let wideContent = workspace.window!.contentView!
        wideContent.layoutSubtreeIfNeeded()
        let permissionFrame = integrated.scrollView.convert(integrated.scrollView.bounds, to: wideContent)
        assert(abs(permissionFrame.midX - (208 + (wideContent.bounds.width - 208) / 2)) < 1,
               "Permissions column is not centered in the workspace content area")
        workspace.window!.setContentSize(compactSize)
        wideContent.layoutSubtreeIfNeeded()
        integrated.known = true
        integrated.permissionDetails = true
        integrated.state.accessibility = true
        for granted in [false, true] {
            integrated.state.screen = granted
            integrated.render()
            workspace.window!.contentView!.layoutSubtreeIfNeeded()
            for row in integrated.rows {
                let icon = row.status.convert(row.status.bounds, to: row)
                let top = row.isFlipped ? icon.minY - row.bounds.minY : row.bounds.maxY - icon.maxY
                assert(abs(icon.minX - row.edgeInsets.left) < 1, "Status icon lost its left inset: \(icon)")
                assert(abs(top - row.edgeInsets.top) < 1, "Status icon lost its top inset: \(icon)")
                assert(icon.size == NSSize(width: 24, height: 24))
                let trailing = row.arrangedSubviews.last!
                let controlRect = trailing.convert(trailing.bounds, to: row)
                assert(abs(row.bounds.maxX - controlRect.maxX - row.edgeInsets.right) < 1,
                       "Action area lost its right inset: \(controlRect)")
            }
        }

        workspace.selectSettingsSection(.general)
        integrated.watch = PermissionWatch(permission: .screen, started: Date())
        let returnsBeforeNavigation = testReturns
        integrated.endWatch(granted: true)
        assert(testReturns == returnsBeforeNavigation && !workspace.isShowingPermissions,
               "Finishing a permission watch replaced a different settings section")
        integrated.watch = PermissionWatch(permission: .screen, started: Date())
        workspace.window!.performClose(nil)
        assert(integrated.watch == nil, "Closing the workspace did not clear the permission watch")
        try! Data("{\"stable_refresh\":true,\"dismissed_stays_closed\":true,\"reopen_count\":20,\"non_key_panel\":true,\"authentication_priority\":true,\"grant_returns_to_setup\":true,\"reopened_once\":true,\"person_quit_stays_quit\":true,\"background_keeps_focus\":true}\n".utf8)
            .write(to: directory.appendingPathComponent("lifecycle-check.json"))
'''
        # Keep this regression independent of the person's current windows.
        source = source.replace('let center = ActivityCenter(flowPage:',
                                'let center = ActivityCenter(store: ActivityStore(root: root), refreshAutomatically: false, flowPage:')
        # This build has no HAEJO_LIVE, so reopen reaches the Live-off
        # presentHome. Replace only that one call (the leading newline keeps
        # the indented Live copy inside #if HAEJO_LIVE from matching too), so
        # the fixture counts the open instead of building and showing the
        # real workspace window.
        live_off = source.split('#else\n    // Without Live the workspace keeps', 1)[1].split('#endif', 1)[0]
        home = '\n        if current { workspace().presentCurrent() } else { workspace().present() }'
        self.assertEqual(1, source.count(home))
        self.assertEqual(1, live_off.count(home))
        self.assertIn('presentHome(current: true)', source.split('@objc func reopen() {', 1)[1].split('\n    }\n', 1)[0])
        source = source.replace(home, '\n        if current { testOpenCount += 1 } else { workspace().present() }')
        self.assertNotIn('workspace().presentCurrent()', source.split('#else\n    // Without Live the workspace keeps', 1)[1].split('#endif', 1)[0])
        source = source.replace('        workspace().presentSettings(.permissions)', '        testOpenCount += 1')
        instrumented = source.replace('        window.makeKeyAndOrderFront(nil)', '        testOpenCount += 1')
        instrumented = instrumented.replace('        NSApp.activate(ignoringOtherApps: true)', '        // Activation disabled in offscreen fixture.')
        instrumented = instrumented.replace('NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.apple.systempreferences"', 'testSettingsFrontmost')
        instrumented = instrumented.replace('guard let settings = settingsWindowFrame() else {', 'guard let settings = testSettingsWindowFrame() else {')
        self.assertEqual(1, instrumented.count('_ = settingsWindowFrame()'))
        instrumented = instrumented.replace('_ = settingsWindowFrame()', '_ = testSettingsWindowFrame()')
        instrumented = instrumented.replace('if !panel.isVisible { panel.orderFrontRegardless() }', 'if !panel.isVisible { testPanelOrders += 1 }')
        for call in ('window.makeKeyAndOrderFront(nil)', 'NSApp.activate(ignoringOtherApps: true)'):
            self.assertIn(call, source.split('func returnToSetup(after permission: Permission) {')[1].split('\n    }')[0])
        instrumented = instrumented.replace('func returnToSetup(after permission: Permission) {', 'func returnToSetup(after permission: Permission) { testReturns += 1')
        quitting = '        resume.disarm(pid: getpid())\n        NSApp.terminate(nil)'
        self.assertEqual(1, source.count(quitting))
        instrumented = instrumented.replace(quitting, '        resume.disarm(pid: getpid())\n        testQuits += 1')
        for title in ('appMenu.addItem(withTitle: "Haejo 종료", action: #selector(quit)', 'menu.addItem(withTitle: "Haejo 종료", action: #selector(quit)'):
            self.assertEqual(1, source.count(title))
        instrumented = instrumented.replace('final class Setup:', 'var testReturns = 0\nvar testQuits = 0\nvar testOpenCount = 0\nvar testSettingsFrontmost = false\nvar testSettingsReads = 0\nvar testPanelOrders = 0\nfunc testSettingsWindowFrame() -> CGRect? { testSettingsReads += 1; return CGRect(x: 20, y: 20, width: 700, height: 700) }\nfinal class Setup:')
        instrumented = instrumented.replace(anchor, fixture+'\n'+anchor)
        with tempfile.TemporaryDirectory(prefix='haejo-window-lifecycle-') as folder:
            folder = Path(folder)
            (folder/'main.swift').write_text(instrumented)
            (folder/'PermissionState.swift').write_bytes((ROOT/'setup/PermissionState.swift').read_bytes())
            (folder/'ActivityCenter.swift').write_bytes((ROOT/'setup/ActivityCenter.swift').read_bytes())
            binary = folder/'HaejoSetup'
            built = subprocess.run(['swiftc', 'main.swift', 'PermissionState.swift', 'ActivityCenter.swift', str(ROOT/'setup/ApprovalCenter.swift'), str(ROOT/'RuntimeStatus.swift'), '-o', str(binary)],
                                   cwd=folder, capture_output=True, text=True, timeout=180)
            self.assertEqual(0, built.returncode, built.stderr)
            output = folder/'snapshot'
            run = subprocess.run([str(binary), '--snapshot', str(output), '--standalone', '--granted',
                                  'control,screen', '--connected', '--brand-assets', str(ROOT/'docs/assets')],
                                 capture_output=True, text=True, timeout=90)
            self.assertEqual(0, run.returncode, run.stderr)
            self.assertEqual({'stable_refresh': True, 'dismissed_stays_closed': True, 'reopen_count': 20,
                              'non_key_panel': True, 'authentication_priority': True,
                              'grant_returns_to_setup': True, 'reopened_once': True,
                              'person_quit_stays_quit': True, 'background_keeps_focus': True},
                             json.loads((output/'lifecycle-check.json').read_text()))
