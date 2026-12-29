import Foundation

// 가정: begin(.stop)은 진행 중인 세션을 무효화하고 nil을 반환한다. 유효 시간은 stage 시점부터 잰다.
func testDirectSession() {
    typealias Session = DirectSession<String>
    let press = DirectCommand.press("Save")
    let fill = DirectCommand.fill("Name", "Haejo")

    func begin(_ s: inout Session, _ command: DirectCommand) -> UInt64 {
        guard let id = s.begin(command) else { preconditionFailure("begin must return an id") }
        return id
    }
    func staged(_ command: DirectCommand) -> (Session, UInt64) {
        var s = Session()
        let id = begin(&s, command)
        precondition(s.stage("A", id: id, now: 100), "current id must stage")
        return (s, id)
    }

    precondition(DirectCommand.parse("") == nil, "empty input must not parse")
    precondition(DirectCommand.parse("   ") == nil, "blank input must not parse")

    // Approval without staging is refused.
    var unstaged = Session()
    let unstagedID = begin(&unstaged, press)
    precondition(unstaged.approve("A", id: unstagedID, now: 101) == nil, "must stage first")

    // Approval returns the exact command, once.
    for command in [press, fill] {
        var (s, id) = staged(command)
        precondition(s.approve("A", id: id, now: 101) == command, "valid approval")
        precondition(s.approve("A", id: id, now: 102) == nil, "approval is consumed once")
        precondition(!s.stage("A", id: id, now: 103), "consumed id cannot be staged again")
        precondition(s.approve("A", id: id, now: 104) == nil, "consumed id stays dead")
    }

    // Time window: after 0.6 s, before 30 s (exclusive).
    let window: [(TimeInterval, Bool)] = [
        (99, false), (100, false), (100.5, false), (100.7, true),
        (129.9, true), (130, false), (131, false),
    ]
    for (now, allowed) in window {
        var (s, id) = staged(press)
        precondition(s.approve("A", id: id, now: now) == (allowed ? press : nil), "window at \(now)")
    }

    // A changed target is refused.
    var (changed, changedID) = staged(press)
    precondition(changed.approve("B", id: changedID, now: 101) == nil, "changed target")

    // stop() cancels a staged command and is idempotent.
    var (stopped, stoppedID) = staged(press)
    stopped.stop()
    stopped.stop()
    precondition(stopped.approve("A", id: stoppedID, now: 101) == nil, "stop cancels approval")
    precondition(!stopped.stage("A", id: stoppedID, now: 102), "stop kills the id")
    let restartedID = begin(&stopped, fill)
    precondition(restartedID != stoppedID, "ids are not reused after stop")
    precondition(stopped.stage("A", id: restartedID, now: 103), "session is usable after stop")
    precondition(stopped.approve("A", id: restartedID, now: 104) == fill, "new command after stop")

    // The .stop command also cancels a staged command.
    var (halted, haltedID) = staged(press)
    precondition(halted.begin(.stop) == nil, "stop needs no approval id")
    precondition(halted.approve("A", id: haltedID, now: 101) == nil, ".stop cancels approval")

    // A target lookup that returns after stop() is ignored.
    var delayed = Session()
    let delayedID = begin(&delayed, press)
    delayed.stop()
    precondition(!delayed.stage("A", id: delayedID, now: 100), "late response after stop")
    precondition(delayed.approve("A", id: delayedID, now: 101) == nil, "late response cannot arm")

    // A newer command supersedes the old id; stale calls leave the new one intact.
    var (s, oldID) = staged(press)
    let newID = begin(&s, fill)
    precondition(newID != oldID, "ids are unique")
    precondition(s.approve("A", id: oldID, now: 101) == nil, "stale approval")
    precondition(s.approve("A", id: newID, now: 101) == nil, "old staging does not carry over")
    precondition(s.stage("B", id: newID, now: 102), "new id stages")
    precondition(!s.stage("A", id: oldID, now: 102.1), "stale staging")
    precondition(s.approve("B", id: oldID, now: 103) == nil, "stale id with current target")
    precondition(s.approve("B", id: newID, now: 103) == fill, "current command survives stale calls")
}

func testDirectFocusAndReadback() {
    let command = DirectCommand.fill("Note", "서울 5시")
    struct Snapshot: Equatable {
        var window = 1, node = 4, context = 7
        var previous = "initial"
    }
    let original = Snapshot()
    var session = DirectSession<Snapshot>()
    let id = session.begin(command)!
    precondition(session.stage(original, id: id, now: 10))
    func decision(_ target: Snapshot, focused: Bool = true, afterFocus: Bool = true,
                  time: Double = 12) -> DirectStep {
        DirectStep.decide(session, target: target, id: id, now: time, command: command,
                          previous: target.previous, focused: focused, afterFocus: afterFocus)
    }
    precondition(decision(original, focused: false, afterFocus: false) == .focus)
    precondition(!session.releasedForExecution)
    precondition(decision(original, focused: false) == .refuseFocus)
    precondition(decision(original, time: 40) == .expired)
    for changed in [Snapshot(window: 2), Snapshot(node: 9), Snapshot(context: 0), Snapshot(previous: "edited")] {
        precondition(decision(changed) == .refuseChange)
    }
    precondition(decision(original) == .dispatch)
    session.stop()
    precondition(decision(original) == .refuseChange)
    precondition(session.approve(original, id: id, now: 13) == nil)
    let next = session.begin(command)!
    let same = Snapshot(previous: "서울 5시")
    precondition(session.stage(same, id: next, now: 20))
    precondition(DirectStep.decide(session, target: same, id: next, now: 21, command: command,
                                   previous: same.previous, focused: false, afterFocus: false) == .unchanged)
    precondition(!session.releasedForExecution)
    var readback = DirectReadback()
    for exact in [false, true, false, true] { precondition(!readback.observe(exact)) }
    precondition(readback.observe(true))
    for text in ["do not click \"Next\"", "메모에 “서울” 입력하지 마", "click \"Next\" and stop"] {
        precondition(DirectCommand.parse(text) == nil)
    }
}

func testCorrectionAndDelayedRollback() {
    let text = "아니, Next 눌러"
    precondition(DirectCommand.request(text, enabled: false) == nil)
    precondition(DirectCommand.request(text, enabled: true) == .press("Next"))
    precondition(DirectCommand.request("아니, 멈춰", enabled: true) == .stop)
    for rejected in ["아니, Next 누르지 마", "Top 눌러 아니, Next 눌러", "아니, 아니, Next 눌러",
                     "아니, 멈춰 눌러", "아니, Next 눌러 그리고 멈춰", "아니, PIN에 “123” 써"] {
        precondition(DirectCommand.request(rejected, enabled: true) == nil)
    }
    var s = DirectSession<String>()
    let old = s.begin(.press("Top"))!
    precondition(s.stage("Top", id: old, now: 0))
    let next = s.begin(DirectCommand.request(text, enabled: true)!)!
    precondition(s.approve("Top", id: old, now: 1) == nil)
    precondition(s.stage("Next", id: next, now: 1))
    precondition(s.approve("Next", id: next, now: 2) == .press("Next"))
    precondition(s.approve("Next", id: next, now: 3) == nil)
    precondition(!s.stage("Top", id: old, now: 8))
    s.beginVerification()
    precondition(s.interruptionNotice != nil)
    s.stop()
    precondition(!s.checkingResult && s.releasedForExecution)

    for (samples, expected) in [([true,true,true,false], false), ([true,true,false,true], false),
                                ([false,false,true,true], true), ([true,true,true,true], true)] {
        var check = DirectReadback(requireStableTail: true)
        for sample in samples { precondition(!check.observe(sample)) }
        precondition(check.confirmedAtEnd == expected)
    }

    // Reads land at 80, 240, 560 and 1060 ms.
    var elapsed = 0
    precondition(DirectReadback.delays.map { elapsed += $0; return elapsed } == [80, 240, 560, 1060])
    // Progress appears once, at the first pair with reads left, and never means success.
    let progressCases: [(samples: [Bool], at: Int?, confirmed: Bool)] = [
        ([true, true, true, true], 2, true), ([false, true, true, true], 3, true),
        ([true, true, false, false], 2, false), ([true, true, true, false], 2, false),
        ([true, true, false, true], 2, false), ([false, true, true, false], 3, false),
        ([false, false, true, true], nil, true), ([true, false, true, false], nil, false),
        ([false, false, false, false], nil, false),
    ]
    for (samples, at, confirmed) in progressCases {
        var check = DirectReadback(requireStableTail: true)
        for (index, sample) in samples.enumerated() {
            precondition(!check.observe(sample), "no early completion")
            let progress = check.takeProgress(revision: 7)
            precondition((progress != nil) == (index + 1 == at), "progress for \(samples)")
            precondition(check.takeProgress(revision: 7) == nil, "progress is taken once")
            if index < 3 { precondition(!check.confirmedAtEnd, "a partial window is not a result") }
        }
        precondition(check.confirmedAtEnd == confirmed, "result for \(samples)")
    }
    // Without the stable tail the second match already completes the check.
    var early = DirectReadback()
    precondition(!early.observe(true) && early.takeProgress(revision: 7) == nil)
    precondition(early.observe(true) && early.takeProgress(revision: 7) == nil)

    // A notice delivered after a stop, a result or a new command is dropped.
    var live = DirectSession<String>()
    let fill = DirectCommand.fill("Note", "hello")
    let liveID = live.begin(fill)!
    precondition(live.stage("Note", id: liveID, now: 0))
    precondition(live.approve("Note", id: liveID, now: 1) == fill)
    live.beginVerification()
    var check = DirectReadback(requireStableTail: true)
    _ = check.observe(true)
    _ = check.observe(true)
    let notice = check.takeProgress(revision: 7)!
    precondition(notice.isCurrent(revision: 7, checkingResult: live.checkingResult))
    precondition(!notice.isCurrent(revision: 8, checkingResult: live.checkingResult))
    live.stop()
    precondition(!notice.isCurrent(revision: 7, checkingResult: live.checkingResult))
    testReadbackSchedule()
}

func testReadbackSchedule() {
    typealias Run = (starts: [Int], ends: [Int], confirmed: Bool)
    // Mock clock with the caller's loop. The value is seen when a read ends,
    // is lost at `rollback`, and a wait interrupted at `stop` throws.
    func run(_ costs: [Int], enabled: Bool, rollback: Int = .max, stop: Int = .max) -> Run {
        var clock = 0
        var result: Run = ([], [], false)
        var check = DirectReadback(requireStableTail: true)
        for (index, cost) in costs.enumerated() {
            clock += DirectReadback.waitMilliseconds(index: index, elapsed: clock, enabled: enabled)
            if clock >= stop { return result }
            result.starts.append(clock)
            clock += cost
            result.ends.append(clock)
            _ = check.observe(clock < rollback)
        }
        result.confirmed = check.confirmedAtEnd
        return result
    }

    for elapsed in [0, 90, 5000] {
        precondition((0..<4).map { DirectReadback.waitMilliseconds(index: $0, elapsed: elapsed, enabled: false) }
                     == [80, 160, 320, 500], "off keeps the relative waits")
    }
    precondition(DirectReadback.waitMilliseconds(index: 0, elapsed: 30, enabled: true) == 50)
    precondition(DirectReadback.waitMilliseconds(index: 0, elapsed: 900, enabled: true) == 0)
    precondition(DirectReadback.waitMilliseconds(index: 3, elapsed: 5000, enabled: true) == 160)
    precondition(DirectReadback.waitMilliseconds(index: 3, elapsed: -5, enabled: true) == 1060)

    // Instant reads: both schedules are the same.
    precondition(run([0, 0, 0, 0], enabled: true).starts == [80, 240, 560, 1060])
    precondition(run([0, 0, 0, 0], enabled: false).starts == [80, 240, 560, 1060])
    // 100 ms reads: 1160 ms in total instead of 1460 ms.
    precondition(run([100, 100, 100, 100], enabled: true).starts == [80, 340, 600, 1060])
    precondition(run([100, 100, 100, 100], enabled: true).ends.last == 1160)
    precondition(run([100, 100, 100, 100], enabled: false).ends.last == 1460)

    for costs in [[0, 0, 0, 0], [20, 20, 20, 20], [100, 100, 100, 100], [300, 300, 300, 300],
                  [900, 0, 0, 0], [0, 0, 900, 0], [0, 0, 0, 900], [2000, 5, 700, 40]] {
        let new = run(costs, enabled: true), old = run(costs, enabled: false)
        precondition(new.confirmed && old.confirmed && new.starts.count == 4)
        precondition(new.ends[3] <= old.ends[3], "never slower for \(costs)")
        precondition(new.starts[3] >= 1060, "full window for \(costs)")
        for index in 1..<4 {
            precondition(new.starts[index] - new.ends[index - 1] >= 160, "no back-to-back reads for \(costs)")
        }
        for time in stride(from: 0, through: 1060, by: 10) {
            precondition(!run(costs, enabled: true, rollback: time).confirmed, "rollback at \(time) for \(costs)")
            precondition(!run(costs, enabled: false, rollback: time).confirmed)
        }
        // A stop during any wait leaves no later read and no result.
        for index in 0..<4 {
            let stopped = run(costs, enabled: true, stop: new.starts[index])
            precondition(stopped.starts == Array(new.starts[..<index]) && !stopped.confirmed, "stop before \(index)")
        }
    }
}
