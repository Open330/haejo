// Headless checks for LiveSafariMonitor in setup/LiveChannel.swift, compiled
// with -D HAEJO_LIVE_SAFARI_MONITOR_TESTING under Swift 6. Every child is a
// synthetic fake script from the test's temporary directory; no launcher,
// Safari, GUI, helper, network or permission is touched.
import CoreGraphics
import Foundation

nonisolated(unsafe) var failures = 0  // main-thread fixture
func expect(_ condition: @autoclosure () -> Bool, _ message: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(message)") }
}

let directory = CommandLine.arguments[1]
let markers = directory + "/markers"
func marker(_ name: String) -> Bool { FileManager.default.fileExists(atPath: markers + "/" + name) }

@MainActor func spin(_ seconds: Double, until done: () -> Bool = { false }) {
    let end = Date().addingTimeInterval(seconds)
    while Date() < end && !done() { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.01)) }
}

@MainActor func allReaped(_ seconds: Double = 4) -> Bool {
    spin(seconds) { LiveChannelChild.unreaped.isEmpty }
    return LiveChannelChild.unreaped.isEmpty
}

let fast = LiveSafariMonitor.Timing(launch: 1.0, check: 0.6, lifetime: 6, closeGrace: 0.1, killGrace: 0.3)

func trust(_ name: String, resolveFails: Bool = false, verifyFails: Bool = false) -> LiveChannelTrust {
    let path = LiveChannelLaunch.realPath(directory + "/" + name) ?? "/nonexistent"
    return LiveChannelTrust(
        resolve: { resolveFails ? .failure(.launcherUntrusted) : .success(path) },
        verify: { pid, _ in !verifyFails && LiveChannelLaunch.executablePath(pid) != nil })
}

@MainActor final class Results {
    var values: [Bool] = []
    func add(_ value: Bool) { values.append(value) }
}

@MainActor func wait(_ results: Results, _ count: Int = 1, _ seconds: Double = 5) {
    spin(seconds) { results.values.count >= count }
}

/// Begin on `script`, optionally wait, check once, return the answers.
@MainActor func outcome(_ script: String, timing: LiveSafariMonitor.Timing = fast, delay: Double = 0.3,
                        bundle: String = "com.apple.Safari") -> [Bool] {
    let monitor = LiveSafariMonitor(testingMonitorTrust: trust(script), timing: timing)
    let results = Results()
    monitor.begin(bundle: bundle, pid: 4242, windowID: 77)
    if delay > 0 { spin(delay) }
    monitor.check { results.add($0) }
    wait(results)
    spin(0.1)
    monitor.stop()
    return results.values
}

@MainActor func argumentChecks() {
    expect(LiveSafariMonitor.arguments(bundle: "com.apple.Safari", pid: 12, windowID: 34)
           == ["live-tab-watch", "com.apple.Safari", "12", "34"], "exact argv after argv[0]")
    expect(LiveSafariMonitor.arguments(bundle: "com.apple.SafariTechnologyPreview", pid: 12, windowID: 34)
           == ["live-tab-watch", "com.apple.SafariTechnologyPreview", "12", "34"], "technology preview")
    for bad in ["com.apple.safari", "com.apple.Safari.evil", "com.google.Chrome", "com.apple.TextEdit", "",
                " com.apple.Safari", "com.apple.Safari\n", "-com.apple.Safari"] {
        expect(LiveSafariMonitor.arguments(bundle: bad, pid: 12, windowID: 34) == nil, "bundle refused \(bad.debugDescription)")
    }
    expect(LiveSafariMonitor.arguments(bundle: "com.apple.Safari", pid: 0, windowID: 34) == nil, "pid 0")
    expect(LiveSafariMonitor.arguments(bundle: "com.apple.Safari", pid: -3, windowID: 34) == nil, "negative pid")
    expect(LiveSafariMonitor.arguments(bundle: "com.apple.Safari", pid: 12, windowID: 0) == nil, "null window")
}

@MainActor func successChecks() {
    expect(outcome("happy") == [true], "R then Y")
    expect(allReaped(), "happy child reaped")
    expect(marker("happy_clean"), "exact B, one C, then EOF")
    expect(!marker("happy_bad"), "argv, env, cwd, fds and stderr are minimal")

    expect(outcome("slow_ready", delay: 0) == [true], "a check before R waits for R")
    expect(allReaped(), "deferred child reaped")

    expect(outcome("eof_after_y") == [true], "Y followed at once by EOF still counts")
    expect(allReaped(), "eof child reaped")

    expect(outcome("happy", bundle: "com.apple.SafariTechnologyPreview") == [false],
           "the fake only answers for com.apple.Safari: U")
    expect(allReaped(), "preview-bundle child reaped")
}

@MainActor func failClosedChecks() {
    for script in ["changed", "unavailable_ready", "unavailable_check", "lowercase", "joined", "extra",
                   "die", "wrong_ready", "double_ready"] {
        expect(outcome(script) == [false], "\(script) fails closed")
        expect(allReaped(), "\(script) child reaped")
    }

    // Y before any C: early, even if a check comes later.
    expect(outcome("early_y", delay: 0.5) == [false], "unsolicited Y fails closed")
    expect(allReaped(), "early_y reaped")

    // No R at all: the launch bound answers.
    var start = Date()
    expect(outcome("silent", delay: 0) == [false], "silent child fails closed")
    let silent = Date().timeIntervalSince(start)
    expect(silent >= 0.8 && silent < 2.0, "launch bound \(silent)")
    expect(allReaped(), "silent reaped")

    // R, then an answer after the check bound.
    start = Date()
    expect(outcome("late_answer", delay: 0.3) == [false], "late answer fails closed")
    let late = Date().timeIntervalSince(start)
    expect(late < 1.6, "check bound \(late)")
    expect(allReaped(), "late reaped")
}

@MainActor func refusalChecks() {
    for (bundle, pid, window) in [("com.apple.TextEdit", pid_t(4242), CGWindowID(77)),
                                  ("com.apple.Safari", getpid(), CGWindowID(77)),
                                  ("com.apple.Safari", pid_t(4242), CGWindowID(0)),
                                  ("com.apple.Safari", pid_t(0), CGWindowID(77))] {
        let monitor = LiveSafariMonitor(testingMonitorTrust: trust("marker_start"), timing: fast)
        let results = Results()
        monitor.begin(bundle: bundle, pid: pid, windowID: window)
        monitor.check { results.add($0) }
        expect(results.values.isEmpty, "never answered synchronously")
        wait(results)
        spin(0.3)
        expect(results.values == [false], "refused \(bundle) \(pid) \(window)")
        expect(!marker("marker_start"), "nothing spawned for a refused target")
        expect(monitor.testingChildPID == nil, "no child for a refused target")
    }

    let unresolved = LiveSafariMonitor(testingMonitorTrust: trust("marker_start", resolveFails: true), timing: fast)
    let r1 = Results()
    unresolved.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    unresolved.check { r1.add($0) }
    wait(r1)
    expect(r1.values == [false], "untrusted launcher fails closed")
    expect(!marker("marker_start"), "unresolved launcher never runs")

    let unverified = LiveSafariMonitor(testingMonitorTrust: trust("verify_target", verifyFails: true), timing: fast)
    let r2 = Results()
    unverified.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    unverified.check { r2.add($0) }
    wait(r2)
    spin(0.3)
    expect(r2.values == [false], "unverified running child fails closed")
    expect(!marker("verify_got_byte"), "no byte ever reaches an unverified child")
    expect(allReaped(), "unverified child discarded")

    let never = LiveSafariMonitor(testingMonitorTrust: trust("happy"), timing: fast)
    let r3 = Results()
    never.check { r3.add($0) }
    expect(r3.values.isEmpty, "check without begin is asynchronous")
    wait(r3)
    expect(r3.values == [false], "check without begin is false")
}

@MainActor func cancellationChecks() {
    // stop() while a check waits: false, the SIGTERM-ignoring child is killed and reaped.
    var slow = fast
    slow.check = 5; slow.launch = 5
    let monitor = LiveSafariMonitor(testingMonitorTrust: trust("hung"), timing: slow)
    let results = Results()
    monitor.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    spin(0.4)
    expect(monitor.testingChildPID != nil, "hung child running")
    monitor.check { results.add($0) }
    spin(0.3)
    expect(results.values.isEmpty, "no answer yet")
    let start = Date()
    monitor.stop()
    wait(results, 1, 1)
    expect(results.values == [false], "pending check cancelled with false")
    expect(Date().timeIntervalSince(start) < 0.5, "cancellation answers promptly")
    expect(allReaped(), "hung child killed and reaped")

    // Never resurrects.
    monitor.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    let again = Results()
    monitor.check { again.add($0) }
    wait(again)
    spin(0.3)
    expect(again.values == [false], "begin after stop stays ended")
    expect(monitor.testingChildPID == nil && LiveChannelChild.unreaped.isEmpty, "no new child after stop")

    // stop() before the launch finishes: the launched child is never kept.
    let early = LiveSafariMonitor(testingMonitorTrust: trust("happy"), timing: fast)
    let r0 = Results()
    early.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    early.check { r0.add($0) }
    early.stop()
    wait(r0)
    expect(r0.values == [false], "stop during launch answers false")
    expect(allReaped(), "stop during launch leaves no child")

    // One check only: the second answers false, the first still succeeds.
    let twice = LiveSafariMonitor(testingMonitorTrust: trust("happy"), timing: fast)
    let r1 = Results(), r2 = Results()
    twice.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    spin(0.3)
    twice.check { r1.add($0) }
    twice.check { r2.add($0) }
    wait(r1); wait(r2)
    expect(r1.values == [true] && r2.values == [false], "one check only: \(r1.values) \(r2.values)")
    let third = Results()
    twice.check { third.add($0) }
    wait(third)
    expect(third.values == [false], "no check after a result")
    twice.stop()
    expect(allReaped(), "twice reaped")

    // A second begin ends the monitor rather than retargeting it.
    let rebegin = LiveSafariMonitor(testingMonitorTrust: trust("happy"), timing: fast)
    let r4 = Results()
    rebegin.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    spin(0.3)
    rebegin.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 78)
    rebegin.check { r4.add($0) }
    wait(r4)
    expect(r4.values == [false], "second begin fails closed")
    expect(allReaped(), "second begin leaves no child")

    // Lifetime: a ready child that is never checked is ended by the cap.
    var short = fast
    short.lifetime = 0.8
    let idle = LiveSafariMonitor(testingMonitorTrust: trust("hung"), timing: short)
    idle.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    spin(0.4)
    expect(!LiveChannelChild.unreaped.isEmpty, "idle child running")
    expect(allReaped(3), "lifetime cap ends the child")
    let r5 = Results()
    idle.check { r5.add($0) }
    wait(r5)
    expect(r5.values == [false], "check after lifetime is false")

    // A monitor released without stop still ends its child by the lifetime cap.
    do {
        let dropped = LiveSafariMonitor(testingMonitorTrust: trust("hung"), timing: short)
        dropped.begin(bundle: "com.apple.Safari", pid: 4242, windowID: 77)
    }
    spin(0.4)
    expect(allReaped(3), "released monitor's child ended by the cap")
}

MainActor.assumeIsolated {
    argumentChecks()
    successChecks()
    failClosedChecks()
    refusalChecks()
    cancellationChecks()
}

if failures == 0 { print("live-safari-monitor-pass") } else { print("failures: \(failures)") }
