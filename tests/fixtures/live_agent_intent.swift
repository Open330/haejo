import Foundation

// Compiled with setup/LiveAgentIntent.swift only. Reads a JSON array of utterances from the path in
// argv[1] and prints one JSON array of plan names. Nothing is sent, stored, spoken or shown.

Thread.detachNewThread {
    Thread.sleep(forTimeInterval: 60)
    FileHandle.standardError.write(Data("live-agent-intent-timeout\n".utf8))
    exit(2)
}

func name(_ intent: LiveAgentIntent) -> String {
    switch intent {
    case .question: return "question"
    case .task: return "task"
    case .save: return "save"
    case .review: return "review"
    }
}

let arguments = CommandLine.arguments
guard arguments.count == 2,
      let data = FileManager.default.contents(atPath: arguments[1]),
      let inputs = try? JSONDecoder().decode([String].self, from: data)
else {
    FileHandle.standardError.write(Data("live-agent-intent-bad-input\n".utf8))
    exit(1)
}

var names: [String] = []
var quick: [Bool] = []
for input in inputs {
    // A quick task is strictly narrower than a task suggestion: never for save, question or review.
    let allowed = LiveAgentIntent.quickTaskAllowed(input)
    guard allowed == LiveAgentIntent.quickTaskAllowed(input),
          !allowed || LiveAgentIntent.plan(input) == .task
    else {
        FileHandle.standardError.write(Data("live-agent-intent-quick-contract\n".utf8))
        exit(1)
    }
    quick.append(allowed)
    let first = LiveAgentIntent.plan(input)
    let again = LiveAgentIntent.plan(input)
    guard first == again else {
        FileHandle.standardError.write(Data("live-agent-intent-nondeterministic\n".utf8))
        exit(1)
    }
    // A literal save presses a button: it suggests execution like a task; questions and reviews never do.
    guard first.suggestsTask == (first == .task || first == .save) else {
        FileHandle.standardError.write(Data("live-agent-intent-suggests\n".utf8))
        exit(1)
    }
    names.append(name(first))
}

guard LiveAgentIntent.save.suggestsTask, LiveAgentIntent.task.suggestsTask,
      !LiveAgentIntent.question.suggestsTask, !LiveAgentIntent.review.suggestsTask
else {
    FileHandle.standardError.write(Data("live-agent-intent-suggests-contract\n".utf8))
    exit(1)
}

// Pathological input stays bounded.
let started = Date()
let huge = String(repeating: "요약해 줘 what is this ", count: 50_000)
let hugeOne = String(repeating: "a", count: 1_000_000)
let wide = String(repeating: "저장 ", count: 119)
guard LiveAgentIntent.plan(huge) == .review, LiveAgentIntent.plan(hugeOne) == .review,
      LiveAgentIntent.plan(wide) == .review, !LiveAgentIntent.quickTaskAllowed(huge),
      !LiveAgentIntent.quickTaskAllowed(hugeOne), !LiveAgentIntent.quickTaskAllowed(wide)
else {
    FileHandle.standardError.write(Data("live-agent-intent-pathological\n".utf8))
    exit(1)
}
for _ in 0..<2_000 { _ = LiveAgentIntent.plan(String(repeating: "왜 ", count: 79)) }
let elapsed = Date().timeIntervalSince(started)
guard elapsed < 20 else {
    FileHandle.standardError.write(Data("live-agent-intent-slow \(elapsed)\n".utf8))
    exit(1)
}

for _ in 0..<2_000 { _ = LiveAgentIntent.quickTaskAllowed(String(repeating: "열어 ", count: 79)) }
let elapsedQuick = Date().timeIntervalSince(started)
guard elapsedQuick < 30 else {
    FileHandle.standardError.write(Data("live-agent-intent-quick-slow \(elapsedQuick)\n".utf8))
    exit(1)
}

let output = try JSONEncoder().encode(names)
print(String(decoding: output, as: UTF8.self))
print(String(decoding: try JSONEncoder().encode(quick), as: UTF8.self))
print("live-agent-intent-pass")
