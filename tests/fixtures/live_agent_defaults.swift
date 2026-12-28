import Foundation

// Compiled with setup/LiveAgentDefaults.swift and the real LiveAgentDestination
// by tests/test_live_agent_defaults.py. Every check uses an in-memory
// UserDefaults; nothing reaches cfprefsd, a plist or the person's settings.

Thread.detachNewThread {
    Thread.sleep(forTimeInterval: 60)
    print("live-agent-defaults-timeout")
    exit(2)
}

final class MemoryDefaults: UserDefaults {
    var store: [String: Any] = [:]
    init() { super.init(suiteName: nil)! }
    override func object(forKey defaultName: String) -> Any? { store[defaultName] }
    override func set(_ value: Any?, forKey defaultName: String) {
        if let value = value { store[defaultName] = value } else { store[defaultName] = nil }
    }
    override func removeObject(forKey defaultName: String) { store[defaultName] = nil }
}

// A MainActor-isolated type holds the counter: Swift 6 forbids a global actor
// on a top-level variable in main.swift, while Swift 5 accepts both forms.
@MainActor enum Tally { static var failures = 0 }
@MainActor func check(_ condition: Bool, _ label: String, line: Int = #line) {
    if !condition { Tally.failures += 1; print("FAIL \(label) (line \(line))") }
}

func destination(pane: String = "%31", id: String = "019b-session-alpha", kind: String = "codex",
                 project: String = "/Users/example/project-zeta", session: String = "work-omega",
                 socket: String = "/private/tmp/tmux-501/sock-kappa") -> LiveAgentDestination {
    LiveAgentDestination(pane: pane, agentSessionID: id, kind: kind, project: project, session: session, socket: socket)
}

@MainActor func off(_ d: LiveAgentDefaults, _ label: String, _ targets: [LiveAgentDestination], line: Int = #line) {
    check(!d.hasPin && !d.quickQuestions && !d.quickSave && !d.quickTasks, label + " flags off", line: line)
    for t in targets {
        check(!d.matches(t), label + " no match", line: line)
    }
}

@MainActor func run() {
    let a = destination()
    let b = destination(pane: "%44", id: "019b-session-beta", socket: "/private/tmp/tmux-501/other")

    // Fresh: everything off, nothing turns on without a pin.
    do {
        let mem = MemoryDefaults()
        let d = LiveAgentDefaults(defaults: mem)
        off(d, "fresh", [a, b])
        check(!LiveAgentDefaults.prefers(a.pane, a.socket, in: mem), "fresh prefers")
        d.setQuickQuestions(true)
        d.setQuickSave(true)
        d.setQuickTasks(true)
        off(d, "flags without pin", [a])
        check(mem.store.isEmpty, "nothing written without a pin")
    }

    // Pin, six identity edges, ordering only, flags.
    do {
        let mem = MemoryDefaults()
        let d = LiveAgentDefaults(defaults: mem)
        d.pin(a)
        check(d.hasPin && d.matches(a), "pinned matches")
        check(!d.quickQuestions && !d.quickSave && !d.quickTasks, "pin starts off")
        check(!d.matches(b), "other agent")
        let edges = [destination(pane: "%32"), destination(id: "019b-session-alphA"), destination(kind: "claude_code"),
                     destination(project: "/Users/example/project-zet"), destination(session: "work-omega "),
                     destination(socket: "/private/tmp/tmux-501/sock-kappb")]
        for (index, edge) in edges.enumerated() { check(!d.matches(edge), "edge \(index)") }
        // Length delimiting: shifting bytes between neighbouring fields is a different agent.
        check(!d.matches(destination(project: "/Users/example/project-zetaw", session: "ork-omega")), "shifted fields")
        check(!d.matches(destination(id: "019b-session-alpha" + "codex", kind: "")), "merged fields")
        // Ordering looks only at pane + socket and never at the other four fields.
        check(LiveAgentDefaults.prefers(a.pane, a.socket, in: mem), "prefers pinned")
        check(LiveAgentDefaults.prefers(a.pane, a.socket, in: mem) && !d.matches(edges[1]), "ordering is not identity")
        check(!LiveAgentDefaults.prefers(b.pane, b.socket, in: mem), "prefers other")
        check(!LiveAgentDefaults.prefers(a.pane, b.socket, in: mem), "prefers mixed socket")
        check(!LiveAgentDefaults.prefers(b.pane, a.socket, in: mem), "prefers mixed pane")
        check(!LiveAgentDefaults.prefers(a.pane + a.socket, "", in: mem), "prefers empty socket")
        check(!LiveAgentDefaults.prefers("", a.pane + a.socket, in: mem), "prefers empty pane")

        d.setQuickSave(true)
        check(!d.quickSave, "save needs questions")
        d.setQuickQuestions(true)
        check(d.quickQuestions && !d.quickSave, "questions on")
        d.setQuickSave(true)
        check(d.quickQuestions && d.quickSave, "save on")
        d.setQuickSave(false)
        check(d.quickQuestions && !d.quickSave, "save off alone")
        d.setQuickSave(true)
        d.setQuickQuestions(false)
        check(!d.quickQuestions && !d.quickSave, "questions off clears save")
        check(d.hasPin && d.matches(a), "flags keep pin")

        // Quick tasks: a separate consent that needs questions and never touches save.
        check(!d.quickTasks, "tasks start off")
        d.setQuickTasks(true)
        check(!d.quickTasks, "tasks need questions")
        d.setQuickQuestions(true)
        check(d.quickQuestions && !d.quickTasks && !d.quickSave, "questions do not turn tasks on")
        d.setQuickTasks(true)
        check(d.quickQuestions && d.quickTasks && !d.quickSave, "tasks on, save untouched")
        d.setQuickSave(true)
        check(d.quickTasks && d.quickSave, "save on keeps tasks")
        d.setQuickSave(false)
        check(d.quickTasks && !d.quickSave, "save off keeps tasks")
        d.setQuickTasks(false)
        check(d.quickQuestions && !d.quickTasks && !d.quickSave, "tasks off alone")
        d.setQuickSave(true)
        d.setQuickTasks(true)
        d.setQuickTasks(false)
        check(d.quickQuestions && d.quickSave && !d.quickTasks, "tasks off keeps save")
        d.setQuickTasks(true)
        d.setQuickQuestions(false)
        check(!d.quickQuestions && !d.quickSave && !d.quickTasks, "questions off clears tasks and save")
        d.setQuickTasks(true)
        check(!d.quickTasks, "tasks stay off once questions are off")
        check(d.hasPin && d.matches(a), "tasks keep pin")

        // Nothing identifying on disk: only the seven schema keys, digests and flags.
        d.setQuickQuestions(true)
        d.setQuickTasks(true)
        let stored = mem.store[LiveAgentDefaults.storageKey] as? [String: Any] ?? [:]
        check(Set(stored.keys) == ["v", "salt", "pin", "order", "questions", "save", "tasks"], "schema keys")
        check((stored["v"] as? Int) == 2 && LiveAgentDefaults.version == 2, "written as v2")
        check((stored["tasks"] as? Bool) == true && (stored["save"] as? Bool) == false, "tasks stored apart")
        d.setQuickQuestions(false)
        check(mem.store.count == 1, "one key only")
        if let plist = try? PropertyListSerialization.data(fromPropertyList: mem.store, format: .xml, options: 0),
           let text = String(data: plist, encoding: .utf8) {
            for field in ["%31", "019b-session", "alpha", "codex", "project-zeta", "example", "work-omega", "omega",
                          "tmux-501", "sock-kappa", "kappa"] {
                check(!text.contains(field), "plain field on disk: " + field)
            }
        } else {
            check(false, "plist")
        }

        // Restore: a new instance over a plist round trip sees the same pin and flags.
        d.setQuickQuestions(true)
        d.setQuickSave(true)
        d.setQuickTasks(true)
        let plist = try! PropertyListSerialization.data(fromPropertyList: mem.store, format: .binary, options: 0)
        let restoredStore = MemoryDefaults()
        restoredStore.store = try! PropertyListSerialization.propertyList(from: plist, options: [], format: nil)
            as! [String: Any]
        let restored = LiveAgentDefaults(defaults: restoredStore)
        check(restored.hasPin && restored.matches(a) && !restored.matches(b), "restored pin")
        check(restored.quickQuestions && restored.quickSave && restored.quickTasks, "restored flags")
        check(LiveAgentDefaults.prefers(a.pane, a.socket, in: restoredStore), "restored ordering")

        // Repin the same agent: fresh salt, flags off, still the same agent.
        let saltBefore = stored["salt"] as? Data
        d.pin(a)
        let after = mem.store[LiveAgentDefaults.storageKey] as? [String: Any] ?? [:]
        check(after["salt"] as? Data != saltBefore && after["pin"] as? Data != stored["pin"] as? Data, "fresh salt")
        check(d.matches(a) && !d.quickQuestions && !d.quickSave && !d.quickTasks, "repin same clears flags")

        // Repin another agent: the old one no longer matches or orders first.
        d.setQuickQuestions(true)
        d.setQuickSave(true)
        d.setQuickTasks(true)
        d.pin(b)
        check(d.matches(b) && !d.matches(a), "repin other")
        check(!d.quickQuestions && !d.quickSave && !d.quickTasks, "repin other clears flags")
        check(LiveAgentDefaults.prefers(b.pane, b.socket, in: mem), "repin prefers new")
        check(!LiveAgentDefaults.prefers(a.pane, a.socket, in: mem), "repin forgets old order")

        // Unpin.
        d.setQuickQuestions(true)
        d.setQuickTasks(true)
        d.clear()
        off(d, "cleared", [a, b])
        check(mem.store.isEmpty, "clear removes the record")
        check(!LiveAgentDefaults.prefers(b.pane, b.socket, in: mem), "cleared prefers")

        // An incomplete destination is never pinned and drops the old pin.
        d.pin(a)
        d.setQuickQuestions(true)
        d.setQuickTasks(true)
        d.pin(destination(id: ""))
        off(d, "incomplete id", [a, destination(id: "")])
        d.pin(a)
        d.pin(destination(pane: ""))
        off(d, "incomplete pane", [a])
        d.pin(a)
        d.pin(destination(socket: ""))
        off(d, "incomplete socket", [a])
    }

    // Corrupt, unknown or inconsistent records all read as no pin and all off.
    do {
        let mem = MemoryDefaults()
        let d = LiveAgentDefaults(defaults: mem)
        d.pin(a)
        d.setQuickQuestions(true)
        d.setQuickSave(true)
        d.setQuickTasks(true)
        let good = mem.store[LiveAgentDefaults.storageKey] as! [String: Any]
        func mutated(_ change: (inout [String: Any]) -> Void) -> Any {
            var copy = good
            change(&copy)
            return copy
        }
        // The .12 (v1) shape of the same record: six keys, no tasks flag.
        var legacy = good
        legacy["v"] = 1
        legacy["tasks"] = nil
        func legacyMutated(_ change: (inout [String: Any]) -> Void) -> Any {
            var copy = legacy
            change(&copy)
            return copy
        }
        let cases: [(String, Any)] = [
            ("string", "not a record"),
            ("array", [good]),
            ("empty", [String: Any]()),
            ("extra key", mutated { $0["pane"] = a.pane }),
            ("missing v", mutated { $0["v"] = nil }),
            ("missing salt", mutated { $0["salt"] = nil }),
            ("missing pin", mutated { $0["pin"] = nil }),
            ("missing order", mutated { $0["order"] = nil }),
            ("missing questions", mutated { $0["questions"] = nil }),
            ("missing save", mutated { $0["save"] = nil }),
            ("missing tasks", mutated { $0["tasks"] = nil }),
            ("future version", mutated { $0["v"] = 3 }),
            ("zero version", mutated { $0["v"] = 0 }),
            ("negative version", mutated { $0["v"] = -2 }),
            ("bool version", mutated { $0["v"] = true }),
            ("float version", mutated { $0["v"] = 2.0 }),
            ("string version", mutated { $0["v"] = "2" }),
            ("v1 label on v2 keys", mutated { $0["v"] = 1 }),
            ("int tasks", mutated { $0["tasks"] = 1 }),
            ("string tasks", mutated { $0["tasks"] = "true" }),
            ("data tasks", mutated { $0["tasks"] = Data([1]) }),
            ("tasks without questions", mutated { $0["questions"] = false; $0["save"] = false }),
            ("v2 extra key", mutated { $0["quickTasks"] = true }),
            ("v1 with tasks key", legacyMutated { $0["tasks"] = false }),
            ("v1 with true tasks", legacyMutated { $0["tasks"] = true }),
            ("v1 extra key", legacyMutated { $0["pane"] = a.pane }),
            ("v1 missing save", legacyMutated { $0["save"] = nil }),
            ("v1 float version", legacyMutated { $0["v"] = 1.0 }),
            ("v1 bool version", legacyMutated { $0["v"] = true }),
            ("v1 string version", legacyMutated { $0["v"] = "1" }),
            ("v1 short pin", legacyMutated { $0["pin"] = Data(repeating: 1, count: 31) }),
            ("v1 int questions", legacyMutated { $0["questions"] = 1 }),
            ("v1 save without questions", legacyMutated { $0["questions"] = false }),
            ("short salt", mutated { $0["salt"] = Data(repeating: 1, count: 16) }),
            ("long pin", mutated { $0["pin"] = Data(repeating: 1, count: 33) }),
            ("string pin", mutated { $0["pin"] = "pin" }),
            ("short order", mutated { $0["order"] = Data() }),
            ("int questions", mutated { $0["questions"] = 1 }),
            ("string save", mutated { $0["save"] = "true" }),
            ("save without questions", mutated { $0["questions"] = false }),
        ]
        for (label, value) in cases {
            mem.store = [LiveAgentDefaults.storageKey: value]
            off(d, label, [a, b])
            check(!LiveAgentDefaults.prefers(a.pane, a.socket, in: mem), label + " prefers")
            d.setQuickQuestions(true)
            d.setQuickSave(true)
            d.setQuickTasks(true)
            off(d, label + " stays off", [a])
        }
        // A digest that was swapped or altered no longer matches.
        mem.store = [LiveAgentDefaults.storageKey: mutated { $0["pin"] = good["order"] }]
        check(d.hasPin && !d.matches(a), "swapped digest")
        mem.store = [LiveAgentDefaults.storageKey: mutated { $0["salt"] = Data(repeating: 7, count: 32) }]
        check(!d.matches(a) && !LiveAgentDefaults.prefers(a.pane, a.socket, in: mem), "altered salt")
        // Repinning over a corrupt record writes a clean one.
        mem.store = [LiveAgentDefaults.storageKey: "garbage"]
        d.pin(a)
        check(d.hasPin && d.matches(a) && !d.quickQuestions && !d.quickTasks, "repin over corrupt")
        // The good record is still accepted.
        mem.store = [LiveAgentDefaults.storageKey: good]
        check(d.matches(a) && d.quickQuestions && d.quickSave && d.quickTasks, "good record")

        // Migration: a .12 v1 record keeps its exact pin, ordering, questions and
        // save before any rewrite, with quick tasks off.
        mem.store = [LiveAgentDefaults.storageKey: legacy]
        check(d.hasPin && d.matches(a) && !d.matches(b), "v1 pin")
        check(LiveAgentDefaults.prefers(a.pane, a.socket, in: mem), "v1 ordering")
        check(!LiveAgentDefaults.prefers(b.pane, b.socket, in: mem), "v1 ordering other")
        check(d.quickQuestions && d.quickSave && !d.quickTasks, "v1 flags, tasks off")
        check((mem.store[LiveAgentDefaults.storageKey] as? [String: Any])?["v"] as? Int == 1, "v1 read does not rewrite")
        // v1 variants with each original flag combination read as written.
        for (questions, save) in [(false, false), (true, false), (true, true)] {
            mem.store = [LiveAgentDefaults.storageKey: legacyMutated { $0["questions"] = questions; $0["save"] = save }]
            check(d.matches(a) && d.quickQuestions == questions && d.quickSave == save && !d.quickTasks,
                  "v1 flags \(questions) \(save)")
        }
        // A v1 record over a plist round trip reads the same.
        let legacyPlist = try! PropertyListSerialization.data(fromPropertyList: [LiveAgentDefaults.storageKey: legacy],
                                                              format: .binary, options: 0)
        let legacyStore = MemoryDefaults()
        legacyStore.store = try! PropertyListSerialization.propertyList(from: legacyPlist, options: [], format: nil)
            as! [String: Any]
        let legacyRestored = LiveAgentDefaults(defaults: legacyStore)
        check(legacyRestored.matches(a) && legacyRestored.quickSave && !legacyRestored.quickTasks, "v1 round trip")
        // A failed tasks enable on v1 without questions writes nothing.
        let quiet = legacyMutated { $0["questions"] = false; $0["save"] = false }
        mem.store = [LiveAgentDefaults.storageKey: quiet]
        d.setQuickTasks(true)
        check(!d.quickTasks && d.matches(a), "v1 tasks need questions")
        check((mem.store[LiveAgentDefaults.storageKey] as? [String: Any])?["v"] as? Int == 1, "denied tasks no rewrite")
        // The first change rewrites v1 as v2 with the same salt, pin and order.
        mem.store = [LiveAgentDefaults.storageKey: legacy]
        d.setQuickTasks(true)
        let migrated = mem.store[LiveAgentDefaults.storageKey] as? [String: Any] ?? [:]
        check(Set(migrated.keys) == ["v", "salt", "pin", "order", "questions", "save", "tasks"], "migrated keys")
        check(migrated["v"] as? Int == 2, "migrated version")
        check(migrated["salt"] as? Data == legacy["salt"] as? Data && migrated["pin"] as? Data == legacy["pin"] as? Data
              && migrated["order"] as? Data == legacy["order"] as? Data, "migrated digests")
        check(d.matches(a) && d.quickQuestions && d.quickSave && d.quickTasks, "migrated flags")
        check(LiveAgentDefaults.prefers(a.pane, a.socket, in: mem), "migrated ordering")
        // Migration through any other setter starts tasks off.
        mem.store = [LiveAgentDefaults.storageKey: legacy]
        d.setQuickSave(false)
        let viaSave = mem.store[LiveAgentDefaults.storageKey] as? [String: Any] ?? [:]
        check(viaSave["v"] as? Int == 2 && viaSave["tasks"] as? Bool == false, "migrated via save")
        check(d.quickQuestions && !d.quickSave && !d.quickTasks, "migrated via save flags")
        // Turning questions off on v1 clears save and keeps tasks off.
        mem.store = [LiveAgentDefaults.storageKey: legacy]
        d.setQuickQuestions(false)
        check(d.matches(a) && !d.quickQuestions && !d.quickSave && !d.quickTasks, "v1 questions off")
        // Repinning or clearing a v1 record leaves everything off.
        mem.store = [LiveAgentDefaults.storageKey: legacy]
        d.pin(b)
        check(d.matches(b) && !d.matches(a) && !d.quickQuestions && !d.quickSave && !d.quickTasks, "v1 repin")
        mem.store = [LiveAgentDefaults.storageKey: legacy]
        d.clear()
        off(d, "v1 cleared", [a, b])
    }
}

let passed = MainActor.assumeIsolated { () -> Bool in
    run()
    return Tally.failures == 0
}
if passed {
    print("live-agent-defaults-pass")
    exit(0)
}
exit(1)
