import AppKit
import Darwin

/// Menu approval state, wired by the app to its approval center (this file
/// does not depend on it).
enum MenuApprovalHooks {
    nonisolated(unsafe) static var enforcing: () -> Bool = { false }
    nonisolated(unsafe) static var anchorLost: () -> Bool = { false }
    /// Turns enforcement on or off; the closure asks which listed
    /// delegations keep running (one Bool per entry).
    nonisolated(unsafe) static var setEnforcing: (_ on: Bool, _ confirm: ([String]) -> [Bool]) -> Bool = { _, _ in true }
}

private func activityInteger(_ value: Any?) -> Int? {
    guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
          !["d","f"].contains(String(cString:n.objCType)), Double(n.intValue) == n.doubleValue else { return nil }
    return n.intValue
}

struct HaejoPreferences {
    var loggingEnabled = true
    var retentionDays = 30
    var showControlBanner = true
    var keepHelperWarm = false
    var helperIdleMinutes = 2
    var requireMenuApproval = false
    var object: [String: Any] {
        ["schema": 1, "logging_enabled": loggingEnabled, "retention_days": retentionDays,
         "show_control_banner": showControlBanner, "keep_helper_warm": keepHelperWarm,
         "helper_idle_minutes": helperIdleMinutes, "require_menu_approval": requireMenuApproval]
    }
    init(_ object: [String: Any] = [:]) {
        func boolean(_ key: String, _ fallback: Bool) -> Bool {
            guard let n = object[key] as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID() else { return fallback }
            return n.boolValue
        }
        loggingEnabled = boolean("logging_enabled", true)
        showControlBanner = boolean("show_control_banner", true)
        keepHelperWarm = boolean("keep_helper_warm", false)
        requireMenuApproval = boolean("require_menu_approval", false)
        if let n = activityInteger(object["helper_idle_minutes"]), (1...10).contains(n) { helperIdleMinutes = n }
        if let n = activityInteger(object["retention_days"]), [7,30,90].contains(n) { retentionDays = n }
    }
}

struct ActivityStep: Equatable {
    var operation: String
    var action: String
    var target: String
    var elapsed: Double
    var outcome = "완료 확인 없음"
    var error = ""
    var ended = false
    var title: String {
        let names = ["observe":"앱 상태 확인", "capture":"앱 화면 확인", "ask":"모델에 판단 요청",
                     "credential_input":"위임된 로그인 필드 확인·입력", "credential_submit":"위임된 로그인 제출",
                     "list_targets":"실행 중인 앱 확인", "document_text":"문서 내용 확인", "menu_state":"메뉴 상태 확인"]
        if operation != "act" { return names[operation] ?? "앱 정보 확인" }
        return ["set_value":"텍스트 입력", "type_text":"텍스트 입력", "menu":"메뉴 실행", "click":"버튼 클릭",
                "double_click":"두 번 클릭", "drag":"드래그", "scroll":"스크롤", "press_key":"키 입력",
                "prepare_window":"작업 창 선택", "reopen_window":"창 다시 열기", "upload":"파일 첨부",
                "select_option":"항목 선택", "read":"결과 확인"][action] ?? "앱 동작 실행"
    }
}

struct ActivityRecord: Equatable {
    let url: URL
    var command = ""
    var target = ""
    var started = Date()
    var elapsed: Double = 0
    var exitCode: Int?
    var steps: [ActivityStep] = []
    var error = ""
    var truncated = false
    var damaged = false
    var foreground: Bool?
    var presentationSkipped = false
    var modelCalls: Int?
    var taskID: String?
    var invocationID: String?
    var complete: Bool { exitCode != nil && !command.isEmpty }
    // The input was delivered and only its result went unseen: not a failure
    // of the action. Shown apart from failures (most "failed" rows on three
    // Macs in November 2026 were sends and saves that had worked).
    var delivered: Bool { (exitCode.map { $0 != 0 } ?? false) && ["commit_unverified", "postcondition_timeout"].contains(error) }
    var failed: Bool { (exitCode.map { $0 != 0 } ?? false) && !delivered }
    /// What to explain: the recorded code, or that none was, unless a failed step below says it.
    var reason: String { !error.isEmpty ? error : failed && !steps.contains { $0.outcome == "실패" } ? "unknown_failure" : "" }
    /// The task_result status, kept only as "held", "stopped" or a Live "review"
    /// (stage "live", no error); any other value is dropped.
    var resultStatus = ""
    /// A Live request it declined to act on (held), that ended before acting
    /// (stopped), or that it handed to the agent panel for review (review):
    /// exit 0, yet neither a success, a send nor a failure. Only `live` runs.
    var liveOutcome: String? {
        complete && exitCode == 0 && command == "live" && ["held", "stopped", "review"].contains(resultStatus) ? resultStatus : nil
    }
    var status: String {
        !complete ? "완료 확인 없음" : delivered ? "실행함 · 결과 미확인" : failed ? "실패"
            : liveOutcome == "held" ? "보류" : liveOutcome == "stopped" ? "중단"
            : liveOutcome == "review" ? activityLiveReviewStatus : "완료"
    }
    /// What the person reads about this run's code: a Live hold or stop never shows a raw code.
    var errorMessage: String? {
        if liveOutcome == "review" { return activityLiveReviewMessage }
        if let outcome = liveOutcome { return activityLiveMessage(error, outcome:outcome) }
        if reason.isEmpty { return nil }
        if command == "live", let live = activityLiveFailures[error] { return live }
        return activityErrorMessage(reason)
    }
    var title: String {
        ["first-run":"첫 작업", "observe":"앱 관찰", "run":"워크플로 실행", "replay":"워크플로 재사용",
         "do":"에이전트 작업", "session":"연속 작업", "batch":"반복 실행", "doctor":"상태 확인",
         "apps":"앱 목록 확인", "launch":"앱 열기", "capture":"화면 확인", "drag":"드래그",
         "web-upload":"파일 첨부", "auth":"Vault 위임 로그인", "windows":"창 목록 확인",
         "open-url":"웹 페이지 열기", "activate":"앱 앞으로 가져오기", "type":"텍스트 입력", "click":"클릭",
         "press":"키 입력", "read":"내용 읽기", "flows":"워크플로 관리", "show":"워크플로 보기",
         "live":"Haejo Live 요청"][command] ?? "Haejo 실행"
    }
    var appName: String {
        ["com.apple.TextEdit":"TextEdit", "com.apple.finder":"Finder", "com.apple.calculator":"계산기",
         "com.apple.Safari":"Safari", "com.google.Chrome":"Chrome"][target] ?? (target.isEmpty ? "이 Mac" : target)
    }
}

/// The task a group of calls was made for (`haejo task start`), from Tasks/<id>/task.json.
struct ActivityTask: Equatable {
    let id: String
    var goal = ""
    var detail = ""                       // agent-written description of the user's request
    var open = true
    var result: String?
    var notes: [ActivityNote] = []        // `haejo task note` / `task end --note`
    var reasons: [String: String] = [:]   // invocation id -> `--why`
}

struct ActivityNote: Equatable {
    let at: Date
    let text: String
}

/// One history row: every call made for one task, or a single call made outside any task.
struct ActivityGroup: Equatable {
    let key: String
    var records: [ActivityRecord]   // newest first
    var taskID: String?
    var task: ActivityTask?
    var isTask: Bool { taskID != nil }
    var started: Date { records.map { $0.started }.min() ?? Date() }
    var latest: Date { records.map { $0.started }.max() ?? Date() }
    var failed: Bool {
        if let task { return !task.open && task.result == "failed" }   // an open task is still in progress
        return records.contains { $0.failed }
    }
    var complete: Bool {
        if let task { return !task.open }
        return records.allSatisfy { $0.complete }
    }
    /// A lone Live hold or stop: shown in neutral colour, neither green nor red.
    var settledWithoutAction: Bool { !isTask && records.first?.liveOutcome != nil }
    var title: String {
        guard let taskID else { return records.first?.title ?? "Haejo 실행" }
        if let goal = task?.goal, !goal.isEmpty { return goal }
        return "작업 \(taskID.prefix(10))"
    }
    var status: String {
        guard isTask else { return records.first?.status ?? "완료 확인 없음" }
        guard let task else { return records.contains { !$0.complete } ? "완료 확인 없음" : "기록만 있음" }
        if task.open { return "진행 중" }
        return ["done":"완료", "failed":"실패", "abandoned":"중단"][task.result ?? ""] ?? "종료"
    }
    var appNames: String {
        var seen: [String] = []
        for r in records.reversed() where !seen.contains(r.appName) { seen.append(r.appName) }
        return seen.prefix(3).joined(separator:", ") + (seen.count > 3 ? " 외 \(seen.count-3)" : "")
    }
}

final class ActivityStore {
    let root: URL
    var logs: URL { root.appendingPathComponent("Logs") }
    var preferencesURL: URL { root.appendingPathComponent("preferences.json") }
    private let pattern = try! NSRegularExpression(pattern: "^(haejo|tacto)-[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}\\.jsonl$")  // tacto-: pre-rename logs
    // Finished runs of earlier days, merged one file per day; each line names its run.
    private let dayPattern = try! NSRegularExpression(pattern: "^haejo-day-[0-9]{8}\\.jsonl$")
    private var cache: [URL: (Date, Int, [ActivityRecord])] = [:]
    let maximumBytes = 1_048_576 + 8192
    let maximumDayBytes = 64 * 1_048_576 + 1_048_576
    func isDay(_ url: URL) -> Bool {
        let name = url.lastPathComponent
        return dayPattern.firstMatch(in:name, range:NSRange(name.startIndex..., in:name)) != nil
    }
    init(root: URL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Haejo")) { self.root = root }
    func ownedDirectory(_ url: URL, create: Bool = false) throws {
        if create { try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.posixPermissions:0o700]) }
        let a = try FileManager.default.attributesOfItem(atPath: url.path)
        guard a[.type] as? FileAttributeType == .typeDirectory, (a[.ownerAccountID] as? NSNumber)?.uint32Value == getuid() else {
            throw NSError(domain:"HaejoActivity", code:1)
        }
    }
    func readPrivate(_ url: URL, limit: Int) throws -> Data {
        let fd = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { throw NSError(domain:NSPOSIXErrorDomain, code:Int(errno)) }
        let handle = FileHandle(fileDescriptor:fd, closeOnDealloc:true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_uid == getuid(), info.st_size <= limit else {
            throw NSError(domain:"HaejoActivity", code:2)
        }
        return try handle.read(upToCount:limit) ?? Data()
    }
    func preferences() throws -> HaejoPreferences {
        guard FileManager.default.fileExists(atPath: preferencesURL.path) else { return HaejoPreferences() }
        try ownedDirectory(root)
        guard let object = try JSONSerialization.jsonObject(with: readPrivate(preferencesURL, limit:16384)) as? [String:Any],
              (object["schema"] == nil || activityInteger(object["schema"]) == 1) else { throw NSError(domain:"HaejoActivity", code:3) }
        return HaejoPreferences(object)
    }
    func save(_ settings: HaejoPreferences) throws {
        try ownedDirectory(root, create:true)
        if let a = try? FileManager.default.attributesOfItem(atPath:preferencesURL.path) {
            guard a[.type] as? FileAttributeType == .typeRegular, (a[.ownerAccountID] as? NSNumber)?.uint32Value == getuid() else {
                throw NSError(domain:"HaejoActivity", code:4)
            }
        }
        let temporary = root.appendingPathComponent(".preferences-" + UUID().uuidString)
        defer { try? FileManager.default.removeItem(at:temporary) }
        let fd = Darwin.open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw NSError(domain:NSPOSIXErrorDomain, code:Int(errno)) }
        let handle = FileHandle(fileDescriptor:fd, closeOnDealloc:true)
        do {
            try handle.write(contentsOf:JSONSerialization.data(withJSONObject:settings.object, options:[.sortedKeys]))
            try handle.synchronize(); try handle.close()
        } catch { try? handle.close(); throw error }
        guard Darwin.rename(temporary.path, preferencesURL.path) == 0 else { throw NSError(domain:NSPOSIXErrorDomain, code:Int(errno)) }
    }
    func files() throws -> [(URL, Date, Int)] {
        guard FileManager.default.fileExists(atPath:logs.path) else { return [] }
        try ownedDirectory(root); try ownedDirectory(logs)
        return try FileManager.default.contentsOfDirectory(at:logs, includingPropertiesForKeys:nil).compactMap { url in
            let name = url.lastPathComponent
            let day = isDay(url)
            guard day || pattern.firstMatch(in:name, range:NSRange(name.startIndex..., in:name)) != nil,
                  let a = try? FileManager.default.attributesOfItem(atPath:url.path),
                  a[.type] as? FileAttributeType == .typeRegular, (a[.ownerAccountID] as? NSNumber)?.uint32Value == getuid(),
                  let size = a[.size] as? Int, size <= (day ? maximumDayBytes : maximumBytes) else { return nil }
            return (url, a[.modificationDate] as? Date ?? .distantPast, size)
        }.sorted { $0.1 > $1.1 }
    }
    func records() throws -> [ActivityRecord] {
        var out: [ActivityRecord] = []
        var keep = Set<URL>()
        for (url, date, size) in try files() {
            if out.count >= 200 { break }
            keep.insert(url)
            if let c = cache[url], c.0 == date && c.1 == size { out += c.2; continue }
            let day = isDay(url)
            guard let data = try? readPrivate(url, limit:day ? maximumDayBytes : maximumBytes) else { continue }
            let found = day ? parseDay(data, modified:date) : [parse(data, url:url, modified:date)]
            cache[url] = (date, size, found); out += found
        }
        cache = cache.filter { keep.contains($0.key) }
        return Array(out.sorted { $0.started > $1.started }.prefix(200))
    }
    /// A day file holds many runs; split by `run`, drop repeats of one line, parse each as its own file.
    func parseDay(_ data: Data, modified: Date) -> [ActivityRecord] {
        guard let text = String(data:data, encoding:.utf8) else { return [] }
        var order: [String] = []
        var lines: [String: [Substring]] = [:]
        var seen = Set<String>()
        for line in text.split(separator:"\n", omittingEmptySubsequences:true) {
            guard let row = try? JSONSerialization.jsonObject(with:Data(line.utf8)) as? [String:Any],
                  let run = row["run"] as? String,
                  pattern.firstMatch(in:run, range:NSRange(run.startIndex..., in:run)) != nil else { continue }
            let sequence = (row["sequence"] as? NSNumber)?.stringValue ?? String(line.hashValue)
            guard seen.insert(run + "#" + sequence).inserted else { continue }
            if lines[run] == nil { order.append(run) }
            lines[run, default: []].append(line)
        }
        return order.map { run in
            parse(Data((lines[run]!.joined(separator:"\n") + "\n").utf8), url:logs.appendingPathComponent(run), modified:modified)
        }
    }
    func parse(_ data: Data, url: URL, modified: Date) -> ActivityRecord {
        var record = ActivityRecord(url:url); record.started = modified
        guard let text = String(data:data, encoding:.utf8) else { record.damaged = true; return record }
        let lines = text.split(separator:"\n", omittingEmptySubsequences:true)
        let formatter = ISO8601DateFormatter(); formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        for (index, line) in lines.enumerated() {
            guard let row = try? JSONSerialization.jsonObject(with:Data(line.utf8)) as? [String:Any],
                  let event = row["event"] as? String, activityInteger(row["schema"]) == 1 else {
                if index < lines.count - 1 || text.hasSuffix("\n") { record.damaged = true }; continue
            }
            let elapsed = (row["elapsed_ms"] as? NSNumber)?.doubleValue ?? 0
            if elapsed.isFinite && elapsed >= 0 && elapsed < 1e12 { record.elapsed = max(record.elapsed, elapsed) }
            if let target = row["target"] as? String { record.target = String(target.prefix(255)) }
            switch event {
            case "command_start":
                record.command = row["command"] as? String ?? ""
                if let id = row["task_id"] as? String, id.utf8.count == 26, id.hasPrefix("t-"),
                   id.utf8.dropFirst(2).allSatisfy({ (0x30...0x39).contains($0) || (0x61...0x66).contains($0) }) { record.taskID = id }
                if let id = row["invocation_id"] as? String, id.utf8.count == 32,
                   id.utf8.allSatisfy({ (0x30...0x39).contains($0) || (0x61...0x66).contains($0) }) { record.invocationID = id }
                if let date = row["at"] as? String, let parsed = formatter.date(from:date) { record.started = parsed }
            case "command_end": record.exitCode = activityInteger(row["exit_code"])
            case "log_truncated": record.truncated = true
            case "task_result":
                record.error = row["error"] as? String ?? ""
                record.foreground = row["foreground_verified"] as? Bool
                record.presentationSkipped = row["presentation_skipped"] as? Bool ?? false
                record.modelCalls = activityInteger(row["model_calls"])
                let result = row["status"] as? String
                // "review" counts only as Live's own hand-off: stage "live", no error code.
                let review = result == "review" && row["stage"] as? String == "live" && row["error"] == nil
                record.resultStatus = result == "held" || result == "stopped" || review ? result! : ""
            case "access_start":
                record.steps.append(ActivityStep(operation:row["operation"] as? String ?? "", action:row["action"] as? String ?? "",
                                                 target:row["target"] as? String ?? "", elapsed:record.elapsed))
            case "access_end":
                if let i = record.steps.firstIndex(where: { !$0.ended && $0.operation == row["operation"] as? String && $0.action == (row["action"] as? String ?? "") }) {
                    record.steps[i].ended = true
                    record.steps[i].error = row["error"] as? String ?? ""
                    record.steps[i].outcome = row["type"] as? String == "error" || row["outcome"] as? String == "exception" ? "실패" : "응답 확인"
                }
            default: break
            }
        }
        // activate and other waits re-read a window that is still opening; in a
        // run that succeeded those reads are retries, not failures to show in red.
        // A Live hold or stop did not succeed by retrying: its reads stay as read.
        if record.complete && !record.failed && record.liveOutcome == nil {
            for i in record.steps.indices where record.steps[i].outcome == "실패" && record.steps[i].operation != "act" {
                record.steps[i].outcome = "다시 확인"
            }
        }
        return record
    }
    var tasks: URL { root.appendingPathComponent("Tasks") }
    func task(_ id: String) -> ActivityTask? {
        let directory = tasks.appendingPathComponent(id)
        guard (try? ownedDirectory(tasks)) != nil, (try? ownedDirectory(directory)) != nil,
              let data = try? readPrivate(directory.appendingPathComponent("task.json"), limit:65536),
              let object = try? JSONSerialization.jsonObject(with:data) as? [String:Any],
              activityInteger(object["schema"]) == 1, object["id"] as? String == id else { return nil }
        var task = ActivityTask(id:id)
        task.goal = String((object["goal"] as? String ?? "").prefix(1000))
        task.detail = String((object["detail"] as? String ?? "").prefix(4000))
        task.open = object["state"] as? String != "closed"
        task.result = object["result"] as? String
        (task.notes, task.reasons) = taskEvents(directory.appendingPathComponent("events.jsonl"))
        return task
    }
    private var eventCache: [URL: (Date, Int, [ActivityNote], [String: String])] = [:]
    /// Decision notes and per-call reasons from a task's events.jsonl, re-read only when it changes.
    func taskEvents(_ url: URL) -> ([ActivityNote], [String: String]) {
        guard let a = try? FileManager.default.attributesOfItem(atPath:url.path),
              let size = a[.size] as? Int, let modified = a[.modificationDate] as? Date else { return ([], [:]) }
        if let c = eventCache[url], c.0 == modified, c.1 == size { return (c.2, c.3) }
        guard let data = try? readPrivate(url, limit:8*1024*1024), let text = String(data:data, encoding:.utf8) else { return ([], [:]) }
        let formatter = ISO8601DateFormatter(); formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        var notes: [ActivityNote] = [], reasons: [String: String] = [:]
        for line in text.split(separator:"\n") where line.contains("\"note\"") || line.contains("\"why\"") {
            guard let row = try? JSONSerialization.jsonObject(with:Data(line.utf8)) as? [String:Any] else { continue }
            if row["event"] as? String == "note", let note = row["text"] as? String,
               let at = (row["at"] as? String).flatMap(formatter.date) {
                notes.append(ActivityNote(at:at, text:String(note.prefix(1000))))
            } else if row["event"] as? String == "invocation_start", let id = row["invocation"] as? String, let why = row["why"] as? String {
                reasons[id] = String(why.prefix(500))
            }
        }
        eventCache[url] = (modified, size, notes, reasons)
        return (notes, reasons)
    }
    /// Calls grouped by the task they were made for, newest activity first.
    func groups() throws -> [ActivityGroup] {
        var byTask: [String: Int] = [:]
        var groups: [ActivityGroup] = []
        for record in try records() {
            if let id = record.taskID {
                if let i = byTask[id] { groups[i].records.append(record); continue }
                byTask[id] = groups.count
                groups.append(ActivityGroup(key:id, records:[record], taskID:id, task:task(id)))
            } else {
                groups.append(ActivityGroup(key:record.url.path, records:[record]))
            }
        }
        for i in groups.indices { groups[i].records.sort { $0.started > $1.started } }
        return groups.sorted { $0.latest > $1.latest }
    }
    func deleteRecords() throws {
        for (url, _, _) in try files() { try FileManager.default.removeItem(at:url) }
        cache.removeAll()
    }
}

private let activityCanvas = NSColor(name:nil) { a in
    a.bestMatch(from:[.aqua,.darkAqua]) == .darkAqua ? NSColor(srgbRed:0.10,green:0.11,blue:0.105,alpha:1) : NSColor(srgbRed:0.975,green:0.973,blue:0.96,alpha:1)
}
private let activitySidebar = NSColor(name:nil) { a in
    a.bestMatch(from:[.aqua,.darkAqua]) == .darkAqua ? NSColor(srgbRed:0.13,green:0.14,blue:0.13,alpha:1) : NSColor(srgbRed:0.94,green:0.94,blue:0.925,alpha:1)
}

private final class ActivityBackground: NSView {
    var fill: NSColor = activityCanvas
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() { effectiveAppearance.performAsCurrentDrawingAppearance { layer?.backgroundColor = fill.cgColor } }
    override func viewDidChangeEffectiveAppearance() { super.viewDidChangeEffectiveAppearance(); needsDisplay = true }
}
private final class ActivityCard: NSStackView {
    var isJumpDestination = false { didSet { needsDisplay = true } }

    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        effectiveAppearance.performAsCurrentDrawingAppearance {
            layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor
            layer?.borderWidth = isJumpDestination ? 2 : 0
            layer?.borderColor = NSColor.controlAccentColor.cgColor
        }
    }
    override func viewDidChangeEffectiveAppearance() { super.viewDidChangeEffectiveAppearance(); needsDisplay = true }
}
private final class ActivityNavigationButton: NSButton {
    func iconRect(for size: NSSize) -> NSRect {
        let slot = NSRect(x: 10, y: bounds.midY - 9, width: 18, height: 18)
        guard size.width > 0, size.height > 0 else { return .zero }
        let scale = min(slot.width / size.width, slot.height / size.height)
        let width = size.width * scale
        let height = size.height * scale
        return NSRect(x: slot.midX - width / 2, y: slot.midY - height / 2, width: width, height: height)
    }

    override func draw(_ dirtyRect: NSRect) {
        let selected = state == .on
        let color = NSColor.labelColor
        if selected || isHighlighted {
            NSColor.controlAccentColor.withAlphaComponent(selected ? 0.12 : 0.06).setFill()
            NSBezierPath(roundedRect:bounds,xRadius:8,yRadius:8).fill()
        }
        let style = NSImage.SymbolConfiguration(pointSize: 15, weight: .medium, scale: .medium)
            .applying(.init(paletteColors: [color]))
        if let symbol = image?.withSymbolConfiguration(style) ?? image {
            symbol.draw(in: iconRect(for: symbol.size), from: .zero, operation: .sourceOver,
                        fraction: 1, respectFlipped: true, hints: nil)
        }
        let paragraph = NSMutableParagraphStyle(); paragraph.lineBreakMode = .byTruncatingTail
        let font = NSFont.systemFont(ofSize: 13, weight: selected ? .semibold : .medium)
        (title as NSString).draw(in:NSRect(x:36,y:(bounds.height-17)/2,width:bounds.width-48,height:18),withAttributes:[.font:font,.foregroundColor:color,.paragraphStyle:paragraph])
    }
}

final class ActivityDocumentStack: NSStackView { override var isFlipped: Bool { true } }

private func activityErrorMessage(_ code: String) -> String {
    ["credential_plan_changed":"검토한 뒤 파일 내용이 바뀌었어요. 파일을 다시 선택해 검토하세요.",
     "credential_plan_invalid":"위임 파일 형식을 확인하세요. 에이전트가 만든 Haejo 위임 파일을 선택하세요.",
     "credential_configuration_invalid":"설정을 읽지 못했어요. 파일과 입력 내용을 확인하세요.",
     "credential_name_invalid":"이름에는 영문·숫자·점·밑줄·하이픈을 사용하세요.",
     "credential_file_unavailable":"등록한 세션 파일을 읽지 못했어요. 파일 위치를 확인하세요.",
     "credential_account_mismatch":"현재 로그인된 계정이 위임한 계정과 달라요.",
     "credential_arguments_invalid":"설정에 필요한 항목을 확인하세요.",
     "vault_provider_invalid":"Vault 서버 주소와 실행·세션 파일의 절대 경로를 확인하세요.",
     "new_window_not_unique":"새 문서 창을 하나로 확인하지 못했어요.",
     "helper_unavailable":"앱 조작 연결을 사용할 수 없어요. 설정의 ‘권한·에이전트 연결’에서 확인하세요.",
     "target_not_found":"대상 앱을 찾지 못했어요.", "no_window_content":"아직 열린 창이 없어요.",
     "observation_unavailable":"앱 상태를 읽지 못했어요.", "aborted_by_user":"사용자가 작업을 중단했어요.",
     "new_document_not_empty":"새 문서가 비어 있지 않아 입력을 멈췄어요.",
     "application_identity_changed":"대상 앱이 바뀌어 작업을 멈췄어요.",
     "text_not_verified":"입력 결과를 확인하지 못했어요.",
     "action_failed":"요청한 동작을 완료하지 못했어요.",
     "commit_unverified":"동작은 보냈어요. 결과는 이 실행에서 확인하지 못했어요.",
     "postcondition_timeout":"동작은 실행했어요. 기대한 결과가 시간 안에 화면에 나타나지 않았어요.",
     "target_missing":"화면에서 대상 요소를 찾지 못해 실행하지 않았어요.",
     "flow_failed":"작업의 한 단계에서 멈췄어요.",
     "page_not_shown":"페이지가 열린 것을 확인하지 못했어요.",
     "target_busy":"다른 작업이 이 앱을 쓰고 있었어요.",
     "screen_locked":"화면이 잠겨 있었어요.",
     "application_not_running":"대상 앱이 실행 중이 아니었어요.",
     "app_control_not_allowed":"macOS가 이 앱의 조작을 허용하지 않았어요.",
     "accessibility_permission_missing":"Haejo Helper를 거치지 않아 앱을 조작할 권한이 없었어요.",
     "window_list_unavailable":"앱이 창 목록을 알려 주지 않았어요.",
     "contract_required":"동작의 효과가 적혀 있지 않아 실행하지 않았어요.",
     "unreported_refusal":"명령 형식이 맞지 않아 실행하지 않았어요.",
     "step_not_authorized":"승인되지 않은 단계가 있어 실행하지 않았어요.",
     "invalid_flow":"작업 내용(flow)을 읽지 못해 실행하지 않았어요.",
     "invalid_parameters":"작업에 필요한 값이 빠져 실행하지 않았어요.",
     "session_invalid_flow":"받은 작업 내용(flow)이 올바르지 않아 실행하지 않았어요.",
     "session_input_timeout":"작업 내용을 기다리다 시간이 지나 끝냈어요.",
     "session_target_mismatch":"작업 대상 앱이 연결한 앱과 달라 실행하지 않았어요.",
     "window_missing_or_ambiguous":"캡처할 창을 하나로 정하지 못했어요.",
     "window_capture_failed":"창을 캡처하지 못했어요.",
     "output_exists":"저장할 파일이 이미 있어 덮어쓰지 않았어요.",
     "gui_session_unavailable":"화면에 접근할 수 없는 곳에서 실행됐어요. tmux 밖 터미널에서 다시 실행하세요.",
     "empty_tree":"앱 화면을 읽을 수 없었어요.",
     "target_ambiguous":"같은 이름의 항목이 여러 개라 하나로 정하지 못했어요.",
     "precondition_failed":"눌러야 할 항목이 비활성 상태였어요.",
     "expect_not_met":"결과가 예상과 달랐어요.",
     "stale_observation":"화면이 도중에 바뀌었을 수 있어 멈췄어요.",
     "target_changed":"누르려던 항목이 도중에 바뀌어 멈췄어요.",
     "target_seen_in_front":"그 앱이 맨 앞에 나와 있어 입력을 멈췄어요.",
     "gated":"승인이나 직접 조작이 필요한 단계에서 멈췄어요.",
     "driver_exception":"동작을 실행하는 중 오류가 났어요.",
     "wait_timeout":"기다린 내용이 시간 안에 화면에 나타나지 않았어요.",
     "application_process_unavailable":"macOS가 앱의 실행 정보를 알려 주지 않았어요.",
     "input_busy":"다른 작업이 입력을 쓰고 있었어요.",
     "indicator_unavailable":"조작 중이라는 화면 표시를 켜지 못했어요.",
     "contract_invalidated":"Flow에 적힌 내용이 화면과 맞지 않아 멈췄어요.",
     "launch_failed":"앱을 열지 못했어요.",
     "window_identity_unavailable":"앱 창을 구분하지 못해 멈췄어요.",
     "new_document_not_verified":"새 문서가 만들어졌는지 확인하지 못했어요.",
     "new_document_not_blank_and_focused":"새 문서를 확인하지 못해 입력하지 않았어요.",
     "new_document_focus_not_verified":"새 문서를 앞으로 가져오지 못해 입력하지 않았어요.",
     "first_run_contract_refused":"첫 작업이 안전 확인을 통과하지 못해 입력하지 않았어요.",
     "new_text_area_not_unique":"새 문서의 입력 위치를 하나로 정하지 못해 입력하지 않았어요.",
     "invalid_action":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "invalid_wait":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "visual_scope_required":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "drag_unavailable":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "explicit_opening_contract_required":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "upload_contract_required":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "attach_contract_required":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "window_preparation_contract_required":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "focused_document_guard_unavailable":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "navigation_contract_required":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "composed_text_aims":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "decision_unavailable":"AI에게 물어보는 단계인데 물어볼 AI가 연결되지 않았어요.",
     "decision_failed":"AI에게 물어보는 단계에서 답을 받지 못했어요.",
     "decision_invalid":"AI에게 물어보는 단계에서 쓸 수 있는 답을 받지 못했어요.",
     "decision_drives_consent":"이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "unverifiable_input_step":"결과를 확인할 방법이 없는 입력 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "selection_label_required":"고를 항목이 적히지 않은 단계가 있어 멈췄어요. Flow를 고쳐야 해요.",
     "invalid_arguments":"명령에 없는 옵션이 있거나 값이 빠져 시작하지 않았어요.",
     "unsupported_schema":"이 버전이 읽을 수 없는 Flow 형식이라 시작하지 않았어요.",
     "invalid_bundle_id":"앱을 번들 ID로 지정하지 않아 찾지 못했어요.",
     "application_not_installed":"설치된 앱에서 찾지 못했어요.",
     "model_not_installed":"이 Mac에서 부를 수 있는 AI(Claude Code·Codex 등)를 찾지 못했어요.",
     "screen_capture_permission_missing":"화면을 볼 권한이 없어 읽지 못했어요. 설정의 ‘권한·에이전트 연결’에서 확인하세요.",
     "launch_timeout":"앱을 여는 데 시간이 오래 걸려 기다리기를 멈췄어요. 앱이 열렸는지 확인하세요.",
     "activation_not_observed":"앱이 맨 앞으로 나온 것을 확인하지 못했어요.",
     "presentation_identity_changed":"앱을 앞으로 가져오는 중에 앱이 바뀌어 멈췄어요.",
     "window_match_none":"조건에 맞는 창을 찾지 못해 실행하지 않았어요.",
     "window_match_ambiguous":"조건에 맞는 창이 여러 개라 실행하지 않았어요.",
     "window_match_paused_too_long":"창을 찾는 중에 오래 멈춰 있어 실행하지 않았어요.",
     "until_timeout":"기다린 내용이 시간 안에 화면에 나타나지 않았어요.",
     "action_unverified":"동작은 보냈지만 결과를 확인하지 못했어요. 화면을 확인하세요.",
     "postcondition_already_true":"기대한 결과가 이미 화면에 있어 다시 실행하지 않았어요.",
     "open_failed":"페이지를 여는 중 오류가 났어요. 열렸는지는 확인하지 못했어요.",
     "invalid_url":"주소 형식이 맞지 않아 열지 않았어요. http나 https로 시작하는 주소가 필요해요.",
     "unknown_flow":"그 이름으로 저장된 Flow가 없어요.",
     "observation_failed":"앱 화면을 읽지 못했어요.",
     "visual_read_failed":"화면 이미지에서 내용을 읽지 못했어요.",
     "menu_read_timeout":"메뉴를 시간 안에 읽지 못해 실행하지 않았어요.",
     "menu_state_unavailable":"메뉴를 누를 수 있는 상태인지 읽지 못해 실행하지 않았어요.",
     "web_runtime_missing":"웹 작업에 필요한 Playwright가 설치되어 있지 않아 실행하지 않았어요.",
     "input_deadline_expired":"입력하기 전에 제한 시간이 지나 실행하지 않았어요.",
     "window_scope_changed":"작업할 창이 바뀌어 실행하지 않았어요.",
     "window_scope_unavailable":"작업할 창을 지정하지 못해 실행하지 않았어요.",
     "window_input_unavailable":"이 창에는 입력할 수 없어 실행하지 않았어요.",
     "save_panel_unavailable":"저장 창을 확인할 수 없어 실행하지 않았어요.",
     "input_cancelled_or_expired":"입력이 취소되었거나 제한 시간이 지나 실행하지 않았어요.",
     "contract_effect_mismatch":"화면에서 확인한 동작의 효과가 Flow에 적힌 것과 달라 실행하지 않았어요.",
     "unverifiable_action":"결과를 확인할 방법이 없는 단계라 실행하지 않았어요.",
     "app_not_named":"어느 앱에서 할 일인지 알 수 없어 시작하지 않았어요. 앱 이름을 같이 말해 주세요.",
     "several_apps_named":"앱을 둘 이상 말해 어디에서 할지 정하지 못했어요. 한 번에 한 앱씩 부탁하세요.",
     "request_not_understood":"부탁한 말을 어떤 작업으로 할지 정하지 못해 멈췄어요.",
     "request_incomplete":"부탁한 말에 빠진 내용이 있어 시작하지 않았어요.",
     "request_failed":"부탁한 일을 끝내지 못했어요. 화면을 확인하세요.",
     "not_logged_in":"AI에 로그인되어 있지 않아 멈췄어요. 터미널에서 그 AI를 한 번 실행해 로그인하세요.",
     "usage_limit":"AI 사용량 한도에 도달해 멈췄어요. 한도가 풀린 뒤 다시 부탁하세요.",
     "organization_access_disabled":"조직에서 이 AI의 사용을 막아 두어 멈췄어요. 관리자에게 확인하세요.",
     "unsupported_client":"설치된 AI 명령이 오래되어 서비스가 받지 않아 멈췄어요. 업데이트하세요.",
     "authentication_failed":"AI 로그인이 만료되었거나 올바르지 않아 멈췄어요. 다시 로그인하세요.",
     "model_refused":"AI가 이 부탁을 하지 않겠다고 답해 멈췄어요.",
     "model_answer_unverified":"요청한 AI 모델의 답인지 확인하지 못해 멈췄어요.",
     "no_next_step":"AI의 답을 받지 못했거나 다음에 할 일을 정하지 못해 멈췄어요.",
     "needs_foreground":"앱이 맨 앞에 있어야 하는 단계라 멈췄어요. 앱을 앞으로 가져온 뒤 다시 부탁하세요.",
     "needs_pointer":"마우스 포인터를 움직여야 하는 단계라 하지 않았어요.",
     "model_timeout":"AI의 답을 기다리다 시간이 지나 멈췄어요.",
     "deadline_exceeded":"정해 둔 작업 시간이 지나 멈췄어요.",
     "screen_limit":"정해 둔 화면 수까지 살펴봤지만 끝내지 못했어요.",
     "candidate_budget_overflow":"화면에 살펴볼 항목이 너무 많아 다 보지 못하고 멈췄어요.",
     "context_budget_overflow":"화면에 살펴볼 항목이 너무 많아 다 보지 못하고 멈췄어요.",
     "context_page_limit":"화면에 살펴볼 항목이 너무 많아 다 보지 못하고 멈췄어요.",
     "candidate_page_limit":"화면에 살펴볼 항목이 너무 많아 다 보지 못하고 멈췄어요.",
     "cancelled":"취소 요청을 받아 멈췄어요.",
     "unknown_failure":"작업이 실패했어요. 원인 코드는 기록되지 않았어요."][code] ?? ("작업을 마치지 못했어요. 오류 코드: " + String(code.prefix(120)))
}

/// Why Haejo Live held a spoken request: fixed sentences only, never the code or anything said.
let activityLiveHolds: [String: String] = [
    "needs_clarification":"요청을 정확히 알아듣지 못해 보류했어요. 다시 말씀해 주세요.",
    "unsupported_intent":"Live에서 아직 지원하지 않는 요청이라 보류했어요.",
    "unknown_flow":"말씀하신 이름의 저장된 Flow를 찾지 못해 보류했어요.",
    "flow_unavailable":"저장된 Flow를 불러오지 못해 보류했어요.",
    "negated":"하지 말라는 말이 함께 들려 보류했어요.",
    "incomplete_correction":"고쳐 말씀하신 내용을 끝까지 알아듣지 못해 보류했어요.",
    "malformed_amount":"금액을 정확히 알아듣지 못해 보류했어요.",
    "amount_missing":"입력할 금액을 알아듣지 못해 보류했어요.",
    "row_required":"금액을 넣을 줄을 함께 말씀해 주셔야 해요.",
    "number_without_role":"번호가 버튼·링크 등 어떤 항목의 번호인지 함께 말씀해 주세요.",
    "scroll_unit_required":"스크롤할 만큼을 함께 말씀해 주세요.",
    "no_reference":"‘그 옆’처럼 기준이 되는 항목이 아직 없어 보류했어요.",
    "target_not_found":"말씀하신 항목을 화면에서 찾지 못했어요.",
    "target_ambiguous":"말씀하신 항목이 여러 개라 하나로 정하지 못했어요.",
    "target_not_eligible":"이 항목에는 Live로 입력할 수 없어 보류했어요.",
    "row_out_of_range":"말씀하신 줄을 화면에서 찾지 못했어요.",
    "rows_ambiguous":"말씀하신 줄을 하나로 정하지 못했어요.",
    "snapshot_incomplete":"화면 정보를 모두 읽지 못해 보류했어요.",
    "label_unavailable":"항목 이름을 확인하지 못해 보류했어요.",
    "already_set":"이미 같은 금액이 들어 있어요.",
    "amount_mismatch":"화면의 금액이 확인한 금액과 달라 제출을 보류했어요.",
    "submit_forbidden":"이 요청에서는 제출하지 않도록 되어 있어 보류했어요.",
    "submit_not_supported":"이 화면에서는 Live로 제출하지 않아요.",
    "undo_unsupported":"Live에서는 되돌리기를 지원하지 않아요.",
    "sensitive_target":"민감한 항목이라 Live로 다루지 않아요.",
    "policy_refused":"안전 규칙에 따라 보류했어요.",
    "survey_none":"말씀하신 종류의 항목이 화면에 없어요.",
    "survey_order_unclear":"항목 순서를 확실히 정할 수 없어 번호를 붙이지 않았어요.",
    "scroll_not_supported":"이 화면에서는 Live로 스크롤하지 않아요.",
    "scroll_incomplete":"스크롤할 영역을 확실히 찾지 못해 보류했어요.",
    "already_at_top":"이미 맨 위예요.", "already_at_bottom":"이미 맨 아래예요.",
]
/// Why a Live request stopped before acting, if the run names it.
let activityLiveStops: [String: String] = [
    "user_stop":"말씀하신 대로 멈췄어요.",
    "confirmation_expired":"확인을 기다리다 시간이 지나 멈췄어요.",
    "deadline":"시간이 지나 멈췄어요.",
    "superseded":"새 요청이 들어와 이전 요청을 멈췄어요.",
    "input_closed":"Live가 닫혀 멈췄어요.",
]
/// Live failures whose generic wording would mislead (another command uses the same code differently).
let activityLiveFailures: [String: String] = [
    "dispatch_unknown":"입력이 들어갔는지 확인하지 못했어요. 화면을 확인한 뒤 필요하면 다시 요청하세요.",
    "live_internal_error":"Live 처리 중 문제가 생겨 멈췄어요.",
    "window_scope_unavailable":"작업할 창을 하나로 정하지 못해 시작하지 않았어요.",
    "session_locked":"화면이 잠겨 있어 시작하지 않았어요.",
    "session_unknown":"화면 잠금 상태를 확인하지 못해 시작하지 않았어요.",
]
/// A Live request handed to the agent panel: waiting for the person's review,
/// never "완료", sent or refused. Nothing ran on screen for it.
let activityLiveReviewStatus = "에이전트 검토"
let activityLiveReviewMessage = "에이전트 패널로 넘겨 검토를 기다려요. 화면에서 실행한 동작은 없어요."
func activityLiveMessage(_ code: String, outcome: String) -> String {
    if outcome == "stopped" { return activityLiveStops[code] ?? "요청을 멈췄어요." }
    if let known = activityLiveHolds[code] { return known }
    if code.hasPrefix("scroll_area_") { return activityLiveHolds["scroll_incomplete"]! }
    return "요청을 보류했어요. 다시 말씀해 주세요."
}

private func activityLabel(_ text: String, _ size: CGFloat = 13, _ weight: NSFont.Weight = .regular, secondary: Bool = false) -> NSTextField {
    let field = NSTextField(wrappingLabelWithString:text)
    field.font = .systemFont(ofSize:size, weight:weight)
    field.textColor = secondary ? .secondaryLabelColor : .labelColor
    field.setContentCompressionResistancePriority(.required, for:.vertical)
    field.setContentCompressionResistancePriority(.defaultLow, for:.horizontal)
    return field
}

/// A list row whose coloured status turns white on the selection colour:
/// red or green words on the blue of a selected row cannot be read.
final class ActivityRowCell: NSTableCellView {
    let mark: NSTextField
    private let markColor: NSColor?
    init(mark: NSTextField) {
        self.mark = mark; markColor = mark.textColor
        super.init(frame: .zero)
    }
    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }
    override var backgroundStyle: NSView.BackgroundStyle {
        didSet { mark.textColor = backgroundStyle == .emphasized ? .alternateSelectedControlTextColor : markColor }
    }
}

final class ActivityCenter: NSWindowController, NSWindowDelegate, NSTableViewDataSource, NSTableViewDelegate, NSSearchFieldDelegate, NSSplitViewDelegate {
    let store: ActivityStore
    var onPermissionsSelected: (() -> Void)?
    var onClose: (() -> Void)?
    /// Runs `haejo uninstall --yes [--remove-data]`; the app quits after it.
    var onUninstall: ((Bool) -> Void)?
    private let queue = DispatchQueue(label:"open330.haejo.activity-reader", qos:.userInitiated)
    private let table = NSTableView()
    private let search = NSSearchField()
    private let filter = NSSegmentedControl(labels:["전체", "실패", "완료 확인 없음"], trackingMode:.selectOne, target:nil, action:nil)
    private let heading = activityLabel("실행 기록", 24, .semibold)
    private let summary = activityLabel("불러오는 중…", 12, secondary:true)
    private let detail = ActivityDocumentStack()
    private let history = NSStackView()
    enum SettingsSection { case general, permissions, vault }
    private let settings = ActivityDocumentStack()
    private let generalPane = NSView()
    private weak var generalScroll: NSScrollView?
    private let moreSettings = NSButton(title: "아래 설정 보기", target: nil, action: nil)
    private let permissionsPane = NSView()
    private let vaultPane = NSView()
    private let content = NSView()
    private let split = NSSplitView()
    private let status = activityLabel("상태 확인 중", 11, secondary:true)
    private let recordStatus = activityLabel("", 12, secondary: true)
    private var deleteRecordsButton: NSButton!
    private let saveStatus = activityLabel("변경 사항은 다음 작업부터 적용됩니다.", 12, secondary:true)
    // Switches, not checkboxes: an unchecked box drew as an empty grey square.
    let logToggle = NSSwitch()
    let bannerToggle = NSSwitch()
    let warmToggle = NSSwitch()
    let approvalToggle = NSSwitch()
    private let helperIdle = NSPopUpButton(frame:.zero,pullsDown:false)
    private let retention = NSPopUpButton(frame:.zero,pullsDown:false)
    private let historyButton = ActivityNavigationButton()
    private let generalButton = ActivityNavigationButton()
    private let permissionsButton = ActivityNavigationButton()
    private let vaultButton = ActivityNavigationButton()
    private let flowsButton = ActivityNavigationButton()
    let flowPage: FlowLibraryPage
    let memoryPage: MemoryPage
    private let memoryButton = ActivityNavigationButton()
    private enum Page {
        case history, flows, memory, general, permissions, vault
        #if HAEJO_LIVE
        case live
        #endif
    }
    private var page = Page.history
    #if HAEJO_LIVE
    /// Live page hooks, wired by the app. This page only calls them on a click
    /// (or Return in the request field); visiting it never runs anything.
    /// Wiring or unwiring a hook updates the buttons at once (from the last
    /// read settings; nothing is re-read or run).
    /// Every hook is main-actor isolated: the app's Live entries are, and this
    /// page calls them only from its own (main-actor) clicks, Return and redraws.
    var onStartLive: (@MainActor () -> Void)? { didSet { updateLiveControls() } }
    var onOpenAgent: (@MainActor () -> Void)? { didSet { updateLiveControls() } }
    /// Hands the person's typed, editable (untrusted) text to the agent panel
    /// as a draft only; true when the panel took it. Never sends.
    var onRequestAgentDraft: (@MainActor (String) -> Bool)? { didSet { updateLiveControls() } }
    /// The person's current Live settings, read on each visit, activation and
    /// before each action. Nil reads as unavailable with every flag off.
    var liveSummary: (@MainActor () -> (available: Bool, pinned: Bool, questions: Bool, save: Bool, tasks: Bool))?
    var showingLivePage: Bool { page == .live }
    static let liveDraftLimit = 2000
    private let liveButton = ActivityNavigationButton()
    private let livePane = NSView()
    private let liveStart = NSButton(title: "라이브 시작", target: nil, action: nil)
    private let liveAgent = NSButton(title: "에이전트에 말하기", target: nil, action: nil)
    private let liveInput = NSTextField(string: "")
    private let liveDraft = NSButton(title: "초안 열기", target: nil, action: nil)
    /// Opens the agent panel, where these settings live; changes nothing itself.
    private let liveSettings = NSButton(title: "에이전트 패널에서 바꾸기", target: nil, action: nil)
    /// The result of the last draft click, shown until the text is edited.
    private var liveDraftNote: (text: String, warn: Bool)?
    private var liveExamples: [NSButton] = []
    private let liveDraftStatus = activityLabel("", 12, secondary: true)
    private let liveNotice = activityLabel("", 12, secondary: true)
    private var livePills: [(NSBox, NSTextField)] = []
    private var liveAvailable = false
    #endif
    private var credentialCenter: CredentialCenter?
    private var allRecords: [ActivityGroup] = []
    private var filtered: [ActivityGroup] = []
    private var selected: String?
    // Whether the person picked that row. An automatic pick is only "the newest
    // when the page was opened", so opening the page again starts from the newest.
    private var pickedByPerson = false
    private var pickingRow = false
    private var timer: Timer?
    private var loading = false
    private let refreshAutomatically: Bool
    private var currentSettings = HaejoPreferences()
    private var rendered: ActivityGroup?
    private let dateFormatter: DateFormatter = { let f = DateFormatter(); f.dateStyle = .medium; f.timeStyle = .short; return f }()

    init(store: ActivityStore = ActivityStore(), refreshAutomatically: Bool = true, flowPage: FlowLibraryPage? = nil, memoryPage: MemoryPage? = nil) {
        self.store = store
        self.flowPage = flowPage ?? FlowLibraryPage()
        self.memoryPage = memoryPage ?? MemoryPage()
        self.refreshAutomatically = refreshAutomatically
        let window = NSWindow(contentRect:NSRect(x:0,y:0,width:1060,height:700), styleMask:[.titled,.closable,.miniaturizable,.resizable], backing:.buffered, defer:false)
        super.init(window:window)
        window.title = "Haejo"; window.titlebarAppearsTransparent = true; window.isReleasedWhenClosed = false
        window.contentMinSize = NSSize(width:900,height:600); window.delegate = self
        window.standardWindowButton(.closeButton)?.setAccessibilityIdentifier("haejo.close")
        window.backgroundColor = .windowBackgroundColor
        let background = ActivityBackground(frame:window.contentView!.bounds); background.wantsLayer = true; window.contentView = background
        if let visible = NSScreen.main?.visibleFrame { window.setContentSize(NSSize(width:max(900,min(1060,visible.width-32)),height:max(600,min(700,visible.height-48)))) }
        build(); window.contentView?.layoutSubtreeIfNeeded(); split.setPosition(300,ofDividerAt:0); window.center()
        #if HAEJO_LIVE
        // Typed requests stay in memory only; a locked screen, sleep or a
        // switched-away session clears them like closing the window does.
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(clearLiveInput),
                                                            name: NSNotification.Name("com.apple.screenIsLocked"), object: nil)
        for name in [NSWorkspace.willSleepNotification, NSWorkspace.sessionDidResignActiveNotification] {
            NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(clearLiveInput), name: name, object: nil)
        }
        // Every edit of the request field (typing, paste, input-method
        // composition) re-checks the draft button and examples.
        NotificationCenter.default.addObserver(self, selector: #selector(liveTextDidChange(_:)),
                                               name: NSControl.textDidChangeNotification, object: liveInput)
        #endif
    }
    required init?(coder:NSCoder) { nil }
    private func column(_ views: [NSView], spacing: CGFloat = 12) -> NSStackView {
        let stack = NSStackView(views:views); stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = spacing
        return stack
    }
    private func button(_ title: String, _ icon: String, _ selector: Selector) -> NSButton {
        let b = NSButton(title:title, image:NSImage(systemSymbolName:icon, accessibilityDescription:title) ?? NSImage(), target:self, action:selector)
        b.bezelStyle = .rounded; b.imagePosition = .imageLeading; b.alignment = .left
        return b
    }
    private func build() {
        guard let root = window?.contentView else { return }
        let sidebar = ActivityBackground(); sidebar.fill = activitySidebar; sidebar.wantsLayer = true
        let brand = activityLabel("Haejo", 23, .bold)
        let logo = NSImageView(); logo.image = NSImage(contentsOf:Bundle.main.url(forResource:"haejo-app", withExtension:"icns") ?? URL(fileURLWithPath:"/nonexistent"))
        logo.imageScaling = .scaleProportionallyUpOrDown; logo.widthAnchor.constraint(equalToConstant:32).isActive = true; logo.heightAnchor.constraint(equalToConstant:32).isActive = true
        let brandRow = NSStackView(views:[logo,brand]); brandRow.spacing = 8
        #if HAEJO_LIVE
        let liveLinks: [(ActivityNavigationButton, String, String, String)] = [(liveButton, "라이브", "waveform", "haejo.activity.live")]
        #else
        let liveLinks: [(ActivityNavigationButton, String, String, String)] = []
        #endif
        let links: [(ActivityNavigationButton, String, String, String)] = liveLinks + [
            (historyButton, "실행 기록", "clock.arrow.circlepath", "haejo.activity.history"),
            (flowsButton, "저장된 Flow", "square.stack.3d.up", "haejo.activity.flows"),
            (memoryButton, "메모리", "book", "haejo.activity.memory"),
            (generalButton, "일반", "slider.horizontal.3", "haejo.activity.settings"),
            (permissionsButton, "권한·에이전트 연결", "checkmark.shield", "haejo.settings.permissions"),
            (vaultButton, "Vault·로그인 위임", "key", "haejo.settings.vault")
        ]
        for (button, title, icon, identifier) in links {
            button.title = title
            button.image = NSImage(systemSymbolName: icon, accessibilityDescription: nil)
            button.setAccessibilityIdentifier(identifier)
            button.font = .systemFont(ofSize: 13, weight: .medium)
            button.target = self
            button.action = #selector(navigate(_:))
            button.bezelStyle = .rounded
            button.isBordered = false
            button.setButtonType(.pushOnPushOff)
            button.wantsLayer = true
            button.layer?.cornerRadius = 8
            button.imagePosition = .imageLeading
            button.alignment = .left
            button.widthAnchor.constraint(equalToConstant: 176).isActive = true
            button.heightAnchor.constraint(equalToConstant: 38).isActive = true
        }
        let tagline = activityLabel("에이전트의 작업 공간", 11, secondary: true)
        let settingsLabel = activityLabel("설정", 11, .semibold, secondary: true)
        let spacer = NSView()
        spacer.setContentHuggingPriority(.init(1), for: .vertical)
        #if HAEJO_LIVE
        let pageLinks: [NSView] = [liveButton, historyButton, flowsButton, memoryButton]
        #else
        let pageLinks: [NSView] = [historyButton, flowsButton, memoryButton]
        #endif
        let side = column([brandRow, tagline] + pageLinks + [
                           settingsLabel, generalButton, permissionsButton, vaultButton, spacer, status], spacing: 4)
        side.setCustomSpacing(20, after: tagline)
        side.setCustomSpacing(18, after: memoryButton)
        status.preferredMaxLayoutWidth = 176
        status.widthAnchor.constraint(lessThanOrEqualToConstant:176).isActive = true
        sidebar.addSubview(side); side.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([side.topAnchor.constraint(equalTo:sidebar.topAnchor,constant:26),side.leadingAnchor.constraint(equalTo:sidebar.leadingAnchor,constant:16),side.trailingAnchor.constraint(equalTo:sidebar.trailingAnchor,constant:-16),side.bottomAnchor.constraint(equalTo:sidebar.bottomAnchor,constant:-20)])
        root.addSubview(sidebar); root.addSubview(content)
        for v in [sidebar,content] { v.translatesAutoresizingMaskIntoConstraints = false }
        NSLayoutConstraint.activate([sidebar.leadingAnchor.constraint(equalTo:root.leadingAnchor),sidebar.topAnchor.constraint(equalTo:root.topAnchor),sidebar.bottomAnchor.constraint(equalTo:root.bottomAnchor),sidebar.widthAnchor.constraint(equalToConstant:208),content.leadingAnchor.constraint(equalTo:sidebar.trailingAnchor),content.trailingAnchor.constraint(equalTo:root.trailingAnchor),content.topAnchor.constraint(equalTo:root.topAnchor),content.bottomAnchor.constraint(equalTo:root.bottomAnchor)])
        buildHistory()
        buildSettings()
        for pane in [generalPane, permissionsPane, vaultPane] { pin(pane, into: content) }
        flowPage.window = window; pin(flowPage.view,into:content); flowPage.view.isHidden = true
        memoryPage.window = window; pin(memoryPage.view,into:content); memoryPage.view.isHidden = true
        #if HAEJO_LIVE
        buildLive(); livePane.isHidden = true
        #endif
        navigate(historyButton)
    }
    private func pin(_ view: NSView, into container: NSView, inset: CGFloat = 24) {
        container.addSubview(view); view.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([view.leadingAnchor.constraint(equalTo:container.leadingAnchor,constant:inset),view.trailingAnchor.constraint(equalTo:container.trailingAnchor,constant:-inset),view.topAnchor.constraint(equalTo:container.topAnchor,constant:inset),view.bottomAnchor.constraint(equalTo:container.bottomAnchor,constant:-inset)])
    }
    private func settingsBody(in pane: NSView, title: String, width: CGFloat? = nil) -> NSView {
        let heading = activityLabel(title, 24, .semibold)
        let body = NSView()
        for view in [heading, body] {
            pane.addSubview(view)
            view.translatesAutoresizingMaskIntoConstraints = false
        }
        NSLayoutConstraint.activate([
            heading.topAnchor.constraint(equalTo: pane.topAnchor),
            heading.leadingAnchor.constraint(equalTo: body.leadingAnchor),
            heading.trailingAnchor.constraint(lessThanOrEqualTo: pane.trailingAnchor, constant: -16),
            body.topAnchor.constraint(equalTo: heading.bottomAnchor, constant: 14),
            body.bottomAnchor.constraint(equalTo: pane.bottomAnchor)
        ])
        if let width {
            NSLayoutConstraint.activate([
                body.widthAnchor.constraint(equalToConstant: width),
                body.centerXAnchor.constraint(equalTo: pane.centerXAnchor)
            ])
        } else {
            NSLayoutConstraint.activate([
                body.leadingAnchor.constraint(equalTo: pane.leadingAnchor, constant: 16),
                body.trailingAnchor.constraint(equalTo: pane.trailingAnchor, constant: -16)
            ])
        }
        return body
    }

    private func buildHistory() {
        history.orientation = .vertical; history.alignment = .leading; history.spacing = 16
        let refresh = button("새로고침", "arrow.clockwise", #selector(refresh))
        let top = NSStackView(views:[heading,NSView(),refresh]); top.alignment = .centerY
        search.placeholderString = "앱 또는 작업 검색"; search.delegate = self; search.setAccessibilityIdentifier("haejo.activity.search")
        search.widthAnchor.constraint(greaterThanOrEqualToConstant:160).isActive = true
        search.heightAnchor.constraint(greaterThanOrEqualToConstant:28).isActive = true
        filter.target = self; filter.action = #selector(applyFilter); filter.selectedSegment = 0
        let tools = NSStackView(views:[search,filter]); tools.spacing = 12
        let list = NSScrollView(); list.hasVerticalScroller = true; list.autohidesScrollers = true
        let col = NSTableColumn(identifier:NSUserInterfaceItemIdentifier("session")); table.addTableColumn(col)
        table.headerView = nil; table.rowHeight = 64; table.intercellSpacing = .zero
        table.style = .fullWidth; table.delegate = self; table.dataSource = self; table.columnAutoresizingStyle = .lastColumnOnlyAutoresizingStyle
        table.setAccessibilityIdentifier("haejo.activity.sessions"); list.documentView = table
        let details = NSScrollView(); details.hasVerticalScroller = true; details.autohidesScrollers = true
        detail.orientation = .vertical; detail.alignment = .leading; detail.spacing = 10
        detail.edgeInsets = NSEdgeInsets(top:24,left:24,bottom:24,right:24); detail.translatesAutoresizingMaskIntoConstraints = false
        details.documentView = detail
        detail.widthAnchor.constraint(equalTo:details.contentView.widthAnchor).isActive = true
        split.isVertical = true; split.dividerStyle = .thin; split.delegate = self
        split.wantsLayer = true; split.layer?.cornerRadius = 10; split.layer?.masksToBounds = true
        split.addArrangedSubview(list); split.addArrangedSubview(details)
        split.setHoldingPriority(.defaultHigh,forSubviewAt:0)
        split.setHoldingPriority(.defaultLow,forSubviewAt:1)
        list.widthAnchor.constraint(greaterThanOrEqualToConstant:240).isActive = true
        details.widthAnchor.constraint(greaterThanOrEqualToConstant:300).isActive = true
        for view in [top,summary,tools,split] { history.addArrangedSubview(view) }
        for v in [top,tools,split] { v.widthAnchor.constraint(equalTo:history.widthAnchor).isActive = true }
        split.heightAnchor.constraint(greaterThanOrEqualToConstant:360).isActive = true
        pin(history,into:content)
    }
    /// A switch with its name beside it; the name is also what VoiceOver reads.
    private func switchRow(_ control: NSSwitch, _ title: String) -> NSView {
        control.setAccessibilityLabel(title); control.controlSize = .small
        let row = NSStackView(views:[control,activityLabel(title,13)])
        row.orientation = .horizontal; row.alignment = .centerY; row.spacing = 10
        return row
    }
    private func settingsCard(_ title: String, _ explanation: String, _ controls: NSView...) -> NSView {
        let stack = ActivityCard(views: [activityLabel(title,16,.semibold), activityLabel(explanation,12,secondary:true)] + controls); stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 12
        stack.edgeInsets = NSEdgeInsets(top:20,left:20,bottom:20,right:20)
        for view in stack.arrangedSubviews where view is NSTextField {
            // Wrap at a readable measure instead of running the full window width.
            view.widthAnchor.constraint(lessThanOrEqualTo:stack.widthAnchor,constant:-40).isActive = true
            view.widthAnchor.constraint(lessThanOrEqualToConstant:640).isActive = true
        }
        stack.wantsLayer = true; stack.layer?.cornerRadius = 12
        return stack
    }
    private func buildSettings() {
        settings.orientation = .vertical; settings.alignment = .leading; settings.spacing = 14
        logToggle.target = self; logToggle.action = #selector(saveSettings)
        bannerToggle.target = self; bannerToggle.action = #selector(saveSettings)
        bannerToggle.setAccessibilityIdentifier("haejo.settings.control-banner")
        logToggle.setAccessibilityIdentifier("haejo.settings.logging")
        retention.addItems(withTitles:["7일", "30일", "90일"]); retention.target = self; retention.action = #selector(saveSettings)
        retention.setAccessibilityIdentifier("haejo.settings.retention")
        retention.setAccessibilityLabel("기록 보관 기간")
        warmToggle.target = self; warmToggle.action = #selector(saveSettings)
        warmToggle.setAccessibilityIdentifier("haejo.settings.keep-helper-warm")
        approvalToggle.target = self; approvalToggle.action = #selector(saveSettings)
        approvalToggle.setAccessibilityIdentifier("haejo.settings.menu-approval")
        helperIdle.addItems(withTitles:(1...10).map { "\($0)분" })
        helperIdle.target = self; helperIdle.action = #selector(saveSettings)
        helperIdle.setAccessibilityIdentifier("haejo.settings.helper-idle")
        helperIdle.setAccessibilityLabel("빠른 실행 종료 대기 시간")
        let warmControls = NSStackView(views:[switchRow(warmToggle,"빠른 실행"),activityLabel("사용하지 않을 때 종료",12,secondary:true),helperIdle])
        warmControls.orientation = .vertical; warmControls.alignment = .leading; warmControls.spacing = 10
        let clearAlways = button("항상 허용 모두 지우기", "xmark.circle", #selector(clearAlwaysApprovals))
        let approvalControls = NSStackView(views:[switchRow(approvalToggle,"메뉴에서 승인"),clearAlways])
        approvalControls.orientation = .vertical; approvalControls.alignment = .leading; approvalControls.spacing = 10
        let remove = button("저장된 기록 모두 삭제…", "trash", #selector(confirmDelete))
        remove.setAccessibilityIdentifier("haejo.settings.delete-records")
        deleteRecordsButton = remove
        recordStatus.isHidden = true
        let retentionRow = NSStackView(views: [activityLabel("보관 기간", 13), retention])
        retentionRow.alignment = .centerY
        retentionRow.spacing = 10
        let historySettings = settingsCard("기록 및 보관",
            "접근한 앱·동작·결과·시간을 이 Mac에 저장합니다. 화면 내용·입력값·프롬프트는 기록하지 않습니다.",
            switchRow(logToggle, "실행 기록 자동 저장"), retentionRow,
            activityLabel("기록을 저장하는 작업을 시작할 때 보관 기간과 100MB 한도에 맞춰 오래된 기록부터 정리합니다.", 12, secondary: true),
            remove, recordStatus)
        let uninstallButton = button("Haejo 제거…", "xmark.bin", #selector(confirmUninstall))
        uninstallButton.setAccessibilityIdentifier("haejo.settings.uninstall")
        let cards = [
            historySettings,
            settingsCard("작업 표시", "끄면 우상단 배너를 숨깁니다. 기존 Haejo 메뉴에서 작업 상태를 확인하거나 중단할 수 있고, Esc로도 중단할 수 있습니다.",
                         switchRow(bannerToggle, "작업 중 배너 표시")),
            settingsCard("메뉴 승인", "결제·전송·삭제처럼 확인이 필요한 단계를 이 Mac의 Haejo 메뉴 카드로 결정합니다. 기본은 꺼짐입니다. 켜면 카드에서 고른 범위(이번만·이 작업 동안·항상)로 진행합니다.",
                         approvalControls),
            settingsCard("빠른 실행", "Haejo Helper를 잠시 켜 두어 다음 작업을 더 빨리 시작합니다. 기본은 꺼짐이며, 아래 시간 동안 쓰지 않으면 스스로 종료합니다.",
                         warmControls)
        ]
        let uninstall = settingsCard("Haejo 제거",
            "이 설치가 만든 haejo 명령·스킬 연결을 지우고 Haejo.app을 휴지통으로 옮깁니다. 실행 기록과 Flow는 고를 때만 함께 지웁니다.",
            uninstallButton)
        settings.edgeInsets = NSEdgeInsets(top:0,left:0,bottom:16,right:0)
        for card in cards {
            settings.addArrangedSubview(card)
            card.widthAnchor.constraint(equalTo: settings.widthAnchor).isActive = true
        }
        if let lastCard = cards.last { settings.setCustomSpacing(24, after: lastCard) }
        settings.addArrangedSubview(uninstall)
        uninstall.widthAnchor.constraint(equalTo: settings.widthAnchor).isActive = true
        settings.addArrangedSubview(activityLabel("Haejo · " + (Bundle.main.object(forInfoDictionaryKey:"HaejoReleaseTag") as? String ?? "개발 버전"),11,secondary:true))
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.scrollerStyle = .legacy
        scroll.autohidesScrollers = false
        scroll.drawsBackground = false
        scroll.contentView.drawsBackground = false
        settings.translatesAutoresizingMaskIntoConstraints = false; scroll.documentView = settings
        generalScroll = scroll
        settings.widthAnchor.constraint(equalTo:scroll.contentView.widthAnchor).isActive = true
        moreSettings.target = self
        moreSettings.action = #selector(scrollToMoreSettings)
        moreSettings.bezelStyle = .rounded
        moreSettings.setAccessibilityIdentifier("haejo.settings.scroll-more")
        scroll.contentView.postsBoundsChangedNotifications = true
        NotificationCenter.default.addObserver(self, selector: #selector(updateMoreSettings),
            name: NSView.boundsDidChangeNotification, object: scroll.contentView)
        let body = settingsBody(in: generalPane, title: "일반")
        let divider = NSBox()
        divider.boxType = .separator
        for subview in [scroll, divider, saveStatus, moreSettings] {
            body.addSubview(subview)
            subview.translatesAutoresizingMaskIntoConstraints = false
        }
        NSLayoutConstraint.activate([
            scroll.topAnchor.constraint(equalTo: body.topAnchor),
            scroll.leadingAnchor.constraint(equalTo: body.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: body.trailingAnchor),
            divider.topAnchor.constraint(equalTo: scroll.bottomAnchor),
            divider.leadingAnchor.constraint(equalTo: body.leadingAnchor),
            divider.trailingAnchor.constraint(equalTo: body.trailingAnchor),
            saveStatus.topAnchor.constraint(equalTo: divider.bottomAnchor, constant: 8),
            saveStatus.leadingAnchor.constraint(equalTo: divider.leadingAnchor),
            saveStatus.trailingAnchor.constraint(lessThanOrEqualTo: moreSettings.leadingAnchor, constant: -12),
            saveStatus.bottomAnchor.constraint(equalTo: body.bottomAnchor, constant: -4),
            moreSettings.centerYAnchor.constraint(equalTo: saveStatus.centerYAnchor),
            moreSettings.trailingAnchor.constraint(equalTo: body.trailingAnchor)
        ])
    }

    @objc private func updateMoreSettings() {
        guard let clip = generalScroll?.contentView else { return }
        moreSettings.isHidden = clip.bounds.maxY >= settings.bounds.maxY - 1
    }

    @objc private func scrollToMoreSettings() {
        guard let scroll = generalScroll else { return }
        let clip = scroll.contentView
        let visible = clip.bounds
        let next = settings.arrangedSubviews.first { $0.frame.minY > visible.minY + 1 && $0.frame.maxY > visible.maxY }
        let lastOffset = max(0, settings.bounds.height - visible.height)
        let y = min(next?.frame.minY ?? visible.maxY, lastOffset)
        clip.scroll(to: NSPoint(x: visible.minX, y: y))
        scroll.reflectScrolledClipView(clip)
    }

    var isShowingPermissions: Bool { page == .permissions }

    func installPermissionsView(_ view: NSView, width: CGFloat? = nil) {
        pin(view, into: settingsBody(in: permissionsPane, title: "권한·에이전트 연결", width: width), inset: 0)
    }

    func selectSettingsSection(_ section: SettingsSection) {
        switch section {
        case .general: navigate(generalButton)
        case .permissions: navigate(permissionsButton)
        case .vault: navigate(vaultButton)
        }
    }

    @objc private func navigate(_ sender: NSButton) {
        #if HAEJO_LIVE
        let livePages: [(ActivityNavigationButton, Page, NSView)] = [(liveButton, .live, livePane)]
        #else
        let livePages: [(ActivityNavigationButton, Page, NSView)] = []
        #endif
        let pages: [(ActivityNavigationButton, Page, NSView)] = livePages + [
            (historyButton, .history, history), (flowsButton, .flows, flowPage.view),
            (memoryButton, .memory, memoryPage.view), (generalButton, .general, generalPane),
            (permissionsButton, .permissions, permissionsPane), (vaultButton, .vault, vaultPane)
        ]
        guard let next = pages.first(where: { $0.0 === sender })?.1 else { return }
        if page == .vault && next != .vault { credentialCenter?.leavePage() }
        page = next
        for (button, destination, pane) in pages {
            let selected = destination == page
            pane.isHidden = !selected
            button.state = selected ? .on : .off
            button.contentTintColor = selected ? .controlAccentColor : .labelColor
            button.needsDisplay = true
        }
        switch page {
        case .memory:
            if refreshAutomatically { memoryPage.refreshIfClean() }
        case .general:
            loadSettings()
        case .permissions:
            onPermissionsSelected?()
        case .vault:
            if credentialCenter == nil {
                let center = CredentialCenter()
                credentialCenter = center
                pin(center.view, into: settingsBody(in: vaultPane, title: "Vault·로그인 위임"), inset: 0)
            }
            if refreshAutomatically { credentialCenter?.loadLists() }
        case .flows:
            window?.contentView?.layoutSubtreeIfNeeded()
            if flowPage.split.subviews[0].frame.width < 240 { flowPage.split.setPosition(300, ofDividerAt: 0) }
            if refreshAutomatically { flowPage.reload() }
        case .history:
            if !pickedByPerson { selected = nil }
            if refreshAutomatically { refresh() }
        #if HAEJO_LIVE
        case .live:
            refreshLivePage()
        #endif
        }
    }
    func presentFlows() {
        navigate(flowsButton)
        bringForward()
    }
    func present() {
        navigate(historyButton)
        bringForward()
    }
    func presentSettings(_ section: SettingsSection) {
        selectSettingsSection(section)
        bringForward()
    }
    private func bringForward() {
        showWindow(nil); window?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps:true)
        if timer == nil { timer = Timer.scheduledTimer(withTimeInterval:2,repeats:true) { [weak self] _ in if self?.window?.isVisible == true && self?.window?.isMiniaturized == false && NSApp.isActive && self?.page == .history { self?.refresh() } } }
    }
    func presentMemory() {
        navigate(memoryButton)
        bringForward()
    }
    func presentCurrent() {
        switch page {
        case .history: present()
        case .flows: presentFlows()
        case .memory: presentMemory()
        case .general: presentSettings(.general)
        case .permissions: presentSettings(.permissions)
        case .vault: presentSettings(.vault)
        #if HAEJO_LIVE
        case .live: presentLive()
        #endif
        }
    }
    func updateStatus(_ text: String) { status.stringValue = text }
    @objc func refresh() {
        guard !loading else { return }; loading = true
        queue.async { [weak self] in
            guard let self else { return }
            let result = Result { (try self.store.groups(), (try? self.store.preferences()) ?? HaejoPreferences()) }
            DispatchQueue.main.async {
                self.loading = false
                switch result {
                case .success(let value): self.allRecords = value.0; self.currentSettings = value.1; self.applyFilter()
                case .failure: self.summary.stringValue = "실행 기록을 읽지 못했어요. 잠시 후 새로고침해 주세요."
                }
            }
        }
    }
    @objc private func applyFilter() {
        let query = search.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)
        filtered = allRecords.filter { r in
            (filter.selectedSegment != 1 || r.failed) && (filter.selectedSegment != 2 || !r.complete)
            && (query.isEmpty || ([r.title, r.status, r.task?.detail ?? ""] + r.records.flatMap { [$0.title, $0.appName] }).joined(separator:" ").localizedCaseInsensitiveContains(query))
        }
        let failed = allRecords.filter { $0.failed }.count
        let calls = allRecords.reduce(0) { $0 + $1.records.count }
        let tasks = allRecords.filter { $0.isTask }.count
        summary.stringValue = allRecords.isEmpty ? (currentSettings.loggingEnabled ? "" : "새 기록 저장 꺼짐") : "최근 \(calls)개 실행" + (tasks > 0 ? " · 작업 \(tasks)개" : "") + " · 실패 \(failed)개 · \(filtered.count)개 표시" + (currentSettings.loggingEnabled ? "" : " · 새 기록 저장 꺼짐")
        pickingRow = true; defer { pickingRow = false }
        table.reloadData()
        if let id = selected, let i = filtered.firstIndex(where: { $0.key == id }) { table.selectRowIndexes(IndexSet(integer:i),byExtendingSelection:false); showDetail(filtered[i]) }
        else if let first = filtered.first { pickedByPerson = false; selected = first.key; table.selectRowIndexes(IndexSet(integer:0),byExtendingSelection:false); table.scrollRowToVisible(0); showDetail(first) }
        else { pickedByPerson = false; selected = nil; showDetail(nil) }
    }
    func controlTextDidChange(_ obj: Notification) {
        #if HAEJO_LIVE
        if obj.object as AnyObject? === liveInput { liveInputChanged(); return }
        #endif
        applyFilter()
    }
    func numberOfRows(in tableView: NSTableView) -> Int { filtered.count }
    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        guard filtered.indices.contains(row) else { return nil }
        let r = filtered[row]
        let title = activityLabel(r.title,13,.semibold)
        let subtitle = activityLabel(r.isTask ? "작업 · 호출 \(r.records.count)회 · \(r.appNames) · \(dateFormatter.string(from:r.latest))" : "\(r.appNames) · \(dateFormatter.string(from:r.latest))",11,secondary:true)
        let mark = activityLabel(r.status,11,.semibold)
        mark.textColor = r.failed ? .systemRed : r.settledWithoutAction ? .secondaryLabelColor : r.status == "실행함 · 결과 미확인" ? .systemOrange : r.status == "진행 중" ? .controlAccentColor : r.status == "기록만 있음" ? .secondaryLabelColor : r.complete ? .systemGreen : .secondaryLabelColor
        let cell = ActivityRowCell(mark: mark)
        title.maximumNumberOfLines = 1; subtitle.maximumNumberOfLines = 1
        title.lineBreakMode = .byTruncatingTail; subtitle.lineBreakMode = .byTruncatingTail
        for v in [title,subtitle,mark] { cell.addSubview(v); v.translatesAutoresizingMaskIntoConstraints = false }
        cell.textField = title
        NSLayoutConstraint.activate([title.leadingAnchor.constraint(equalTo:cell.leadingAnchor,constant:12),title.topAnchor.constraint(equalTo:cell.topAnchor,constant:13),title.trailingAnchor.constraint(lessThanOrEqualTo:mark.leadingAnchor,constant:-8),mark.trailingAnchor.constraint(equalTo:cell.trailingAnchor,constant:-12),mark.topAnchor.constraint(equalTo:title.topAnchor),subtitle.leadingAnchor.constraint(equalTo:title.leadingAnchor),subtitle.trailingAnchor.constraint(equalTo:cell.trailingAnchor,constant:-12),subtitle.topAnchor.constraint(equalTo:title.bottomAnchor,constant:5)])

        return cell
    }
    func tableViewSelectionDidChange(_ notification: Notification) {
        guard !pickingRow, filtered.indices.contains(table.selectedRow) else { return }
        pickedByPerson = true
        let group = filtered[table.selectedRow]; selected = group.key; showDetail(group)
    }
    private func showDetail(_ g: ActivityGroup?) {
        if let g, rendered == g { return }
        rendered = g
        for v in detail.arrangedSubviews { detail.removeArrangedSubview(v); v.removeFromSuperview() }
        guard let g else {
            detail.addArrangedSubview(activityLabel(allRecords.isEmpty ? (currentSettings.loggingEnabled ? "아직 실행 기록이 없어요" : "실행 기록 저장이 꺼져 있어요") : "조건에 맞는 기록이 없어요",20,.semibold))
            detail.addArrangedSubview(activityLabel(currentSettings.loggingEnabled ? "Haejo로 작업하면 접근 내역과 결과가 여기에 표시됩니다." : "설정에서 켜면 다음 작업부터 기록을 남깁니다.",13,secondary:true)); layoutDetail(); return
        }
        if g.isTask { showTask(g); layoutDetail(); return }
        let r = g.records[0]
        detail.addArrangedSubview(activityLabel(r.title,20,.semibold))
        detail.addArrangedSubview(activityLabel("\(r.appName) · \(r.status)",13,.medium))
        detail.addArrangedSubview(activityLabel(dateFormatter.string(from:r.started),12,secondary:true))
        var metrics = String(format:"%.2f초 · 동작 %d회",r.elapsed/1000,r.steps.filter { $0.operation == "act" }.count)
        if let calls = r.modelCalls { metrics += " · 모델 호출 \(calls)회" }
        detail.addArrangedSubview(activityLabel(metrics,12,secondary:true))
        if r.foreground == true { detail.addArrangedSubview(activityLabel("결과 문서를 앞으로 표시했어요.",12,.medium)) }
        if r.foreground == false { detail.addArrangedSubview(activityLabel(r.presentationSkipped ? "설정에 따라 백그라운드로 완료했어요." : "결과 화면 표시를 확인하지 못했어요.",12,secondary:true)) }
        if let message = r.errorMessage { detail.addArrangedSubview(activityLabel(message,12,secondary:r.liveOutcome != nil)) }
        if r.truncated || r.damaged { detail.addArrangedSubview(activityLabel(r.truncated ? "용량 제한으로 일부 접근 기록이 생략됐습니다." : "일부 기록이 손상되어 읽을 수 없습니다.",12,secondary:true)) }
        let divider = NSBox(); divider.boxType = .separator; detail.addArrangedSubview(divider)
        if r.steps.isEmpty { detail.addArrangedSubview(activityLabel("세부 접근 내역이 없는 실행입니다.",12,secondary:true)) }
        addSteps(r)
        layoutDetail()
    }
    /// A task: its goal and state, then every call made for it in order, each with its steps.
    private func showTask(_ g: ActivityGroup) {
        detail.addArrangedSubview(activityLabel(g.title,20,.semibold))
        let failures = g.records.filter { $0.failed }.count
        detail.addArrangedSubview(activityLabel("작업 · \(g.status) · 호출 \(g.records.count)회" + (failures > 0 ? " (실패 \(failures))" : ""),13,.medium))
        detail.addArrangedSubview(activityLabel("\(dateFormatter.string(from:g.started)) – \(dateFormatter.string(from:g.latest)) · \(g.appNames)",12,secondary:true))
        if let id = g.taskID { detail.addArrangedSubview(activityLabel(id,11,secondary:true)) }
        if let task = g.task, !task.detail.isEmpty {
            detail.addArrangedSubview(activityLabel("요청 설명",12,.semibold))
            detail.addArrangedSubview(activityLabel(task.detail,13))
        }
        // Newest first and bounded, so a long task stays readable and the 2-second refresh stays cheap.
        let shown = g.records.prefix(ActivityCenter.taskCallLimit)
        if g.records.count > shown.count { detail.addArrangedSubview(activityLabel("최근 \(shown.count)회를 최신순으로 표시합니다 (전체 \(g.records.count)회).",12,secondary:true)) }
        else if g.records.count > 1 { detail.addArrangedSubview(activityLabel("최신순으로 표시합니다.",12,secondary:true)) }
        // Decision notes interleave by time with the calls shown; older notes past the window are omitted with them.
        let oldestShown = shown.last?.started ?? .distantPast
        var notes = (g.task?.notes ?? []).filter { g.records.count <= shown.count || $0.at >= oldestShown }.sorted { $0.at > $1.at }
        func addNotes(after date: Date?) {
            while let note = notes.first, date.map({ note.at >= $0 }) ?? true {
                notes.removeFirst()
                let icon = NSImageView(image:NSImage(systemSymbolName:"text.bubble",accessibilityDescription:"판단") ?? NSImage())
                icon.contentTintColor = .controlAccentColor
                icon.widthAnchor.constraint(equalToConstant:18).isActive = true
                icon.heightAnchor.constraint(equalToConstant:18).isActive = true
                let texts = column([activityLabel("판단 · " + note.text,13,.medium),activityLabel(dateFormatter.string(from:note.at),11,secondary:true)],spacing:4)
                let divider = NSBox(); divider.boxType = .separator; detail.addArrangedSubview(divider)
                let row = NSStackView(views:[icon,texts]); row.alignment = .top; row.spacing = 12
                detail.addArrangedSubview(row)
            }
        }
        for (offset, r) in shown.enumerated() {
            addNotes(after:r.started)
            let index = g.records.count - 1 - offset
            let divider = NSBox(); divider.boxType = .separator; detail.addArrangedSubview(divider)
            let head = activityLabel("\(index+1). \(r.title) · \(r.appName) · \(r.status)",14,.semibold)
            if r.failed { head.textColor = .systemRed }
            detail.addArrangedSubview(head)
            if let id = r.invocationID, let why = g.task?.reasons[id] { detail.addArrangedSubview(activityLabel("이유 · " + why,12,.medium)) }
            var metrics = dateFormatter.string(from:r.started) + String(format:" · %.2f초 · 동작 %d회",r.elapsed/1000,r.steps.filter { $0.operation == "act" }.count)
            if let calls = r.modelCalls { metrics += " · 모델 호출 \(calls)회" }
            detail.addArrangedSubview(activityLabel(metrics,11,secondary:true))
            if let message = r.errorMessage { detail.addArrangedSubview(activityLabel(message,12,secondary:r.liveOutcome != nil)) }
            if r.truncated || r.damaged { detail.addArrangedSubview(activityLabel(r.truncated ? "용량 제한으로 일부 접근 기록이 생략됐습니다." : "일부 기록이 손상되어 읽을 수 없습니다.",12,secondary:true)) }
            addSteps(r, limit:ActivityCenter.taskStepLimit)
        }
        addNotes(after:nil)
    }
    static let taskCallLimit = 30
    static let taskStepLimit = 6
    private func addSteps(_ r: ActivityRecord, limit: Int = .max) {
        if r.steps.count > limit { detail.addArrangedSubview(activityLabel("단계 \(r.steps.count)개 중 처음 \(limit)개",11,secondary:true)) }
        for step in r.steps.prefix(limit) {
            let icon = NSImageView(image:NSImage(systemSymbolName:step.outcome == "실패" ? "exclamationmark.circle" : step.operation == "observe" ? "eye" : "cursorarrow",accessibilityDescription:nil) ?? NSImage())
            icon.contentTintColor = step.outcome == "실패" ? .systemRed : .secondaryLabelColor
            icon.widthAnchor.constraint(equalToConstant:18).isActive = true
            icon.heightAnchor.constraint(equalToConstant:18).isActive = true
            let texts = column([activityLabel(step.title,13,.medium),activityLabel(String(format:"%.2f초 · %@",step.elapsed/1000,step.outcome),11,secondary:true)],spacing:4)
            if !step.error.isEmpty { texts.addArrangedSubview(activityLabel(activityErrorMessage(step.error),11,secondary:true)) }
            let row = NSStackView(views:[icon,texts]); row.alignment = .top; row.spacing = 12
            detail.addArrangedSubview(row)
        }
    }
    private func layoutDetail() {
        for v in detail.arrangedSubviews { v.widthAnchor.constraint(equalTo:detail.widthAnchor,constant:-48).isActive = true; if let f = v as? NSTextField { f.preferredMaxLayoutWidth = max(200,detail.frame.width-48) } }
        detail.layoutSubtreeIfNeeded(); detail.setFrameSize(NSSize(width:detail.frame.width,height:detail.fittingSize.height))
    }
    private func loadSettings() {
        do { currentSettings = try store.preferences(); saveStatus.stringValue = "변경 사항은 다음 작업부터 적용됩니다." }
        catch { saveStatus.stringValue = "설정을 읽지 못했어요. 기본값을 표시합니다."; currentSettings = HaejoPreferences() }
        logToggle.state = currentSettings.loggingEnabled ? .on : .off
        bannerToggle.state = currentSettings.showControlBanner ? .on : .off
        warmToggle.state = currentSettings.keepHelperWarm ? .on : .off
        approvalToggle.state = currentSettings.requireMenuApproval || MenuApprovalHooks.enforcing() ? .on : .off
        if MenuApprovalHooks.anchorLost() {
            saveStatus.stringValue = "메뉴에서 승인 상태가 키체인에서 지워져 꺼진 상태입니다. 다시 켜면 이어서 적용됩니다."
        }
        helperIdle.selectItem(at:currentSettings.helperIdleMinutes-1)
        helperIdle.isEnabled = currentSettings.keepHelperWarm
        retention.selectItem(at:[7,30,90].firstIndex(of:currentSettings.retentionDays) ?? 1)
    }
    @objc private func saveSettings(_ sender: Any? = nil) {
        var desired = currentSettings; desired.showControlBanner = bannerToggle.state == .on
        desired.loggingEnabled = logToggle.state == .on
        desired.keepHelperWarm = warmToggle.state == .on
        desired.requireMenuApproval = approvalToggle.state == .on
        desired.helperIdleMinutes = max(1,helperIdle.indexOfSelectedItem+1)
        desired.retentionDays = [7,30,90][max(0,retention.indexOfSelectedItem)]
        do { try store.save(desired); currentSettings = desired; helperIdle.isEnabled = desired.keepHelperWarm; saveStatus.stringValue = "저장했어요. 다음 작업부터 적용됩니다."
             // The switch itself (a click in this window) turns enforcement on or off.
             if (sender as AnyObject?) === approvalToggle,
                !MenuApprovalHooks.setEnforcing(desired.requireMenuApproval, Self.confirmDelegations) {
                 // Show what is actually in effect.
                 let actual = MenuApprovalHooks.enforcing()
                 desired.requireMenuApproval = actual
                 try? store.save(desired); currentSettings = desired
                 approvalToggle.state = actual ? .on : .off
                 saveStatus.stringValue = actual ? "메뉴에서 승인을 끄지 못했어요. 켜진 상태를 유지합니다." : "메뉴에서 승인을 켜지 못했어요. 꺼진 상태를 유지합니다."
             }
             NotificationCenter.default.post(name:Notification.Name("open330.haejo.menu-approval.changed"), object:nil) }
        catch { loadSettings(); saveStatus.stringValue = "설정을 저장하지 못했어요. 이전 설정을 유지합니다." }
    }
    /// Once, when menu approval is turned on: which existing credential
    /// delegations keep signing in without a card.
    static func confirmDelegations(_ list: [String]) -> [Bool] {
        guard !list.isEmpty else { return [] }
        let alert = NSAlert()
        alert.messageText = "위임해 둔 로그인을 계속 카드 없이 쓸까요?"
        alert.informativeText = "선택한 위임은 메뉴에서 승인을 켠 뒤에도 확인 카드 없이 로그인합니다."
        let boxes = list.map { d -> NSButton in
            let box = NSButton(checkboxWithTitle: d, target: nil, action: nil); box.state = .on; return box
        }
        let stack = NSStackView(views: boxes); stack.orientation = .vertical; stack.alignment = .leading
        stack.frame = NSRect(x: 0, y: 0, width: 360, height: CGFloat(boxes.count) * 24)
        alert.accessoryView = stack
        alert.addButton(withTitle: "확인")
        alert.runModal()
        return boxes.map { $0.state == .on }
    }
    @objc private func clearAlwaysApprovals() {
        NotificationCenter.default.post(name:Notification.Name("open330.haejo.menu-approval.clear-always"), object:nil)
        saveStatus.stringValue = "항상 허용을 모두 지웠어요."
    }
    @objc private func confirmUninstall() {
        guard let window else { return }
        let alert = NSAlert(); alert.messageText = "Haejo를 제거할까요?"
        alert.informativeText = "haejo 명령과 Claude Code·Codex 스킬 연결을 지우고 Haejo.app을 휴지통으로 옮긴 뒤 종료합니다. 휴지통에서 되돌릴 수 있습니다."
        let data = NSButton(checkboxWithTitle:"실행 기록과 Flow도 함께 삭제", target:nil, action:nil)
        data.state = .off; alert.accessoryView = data
        alert.addButton(withTitle:"제거"); alert.addButton(withTitle:"취소")
        alert.buttons.first?.hasDestructiveAction = true
        alert.beginSheetModal(for:window) { [weak self] response in
            guard response == .alertFirstButtonReturn, let self else { return }
            self.onUninstall?(data.state == .on)
        }
    }
    @objc private func confirmDelete() {
        guard let window, deleteRecordsButton.isEnabled else { return }
        let alert = NSAlert(); alert.messageText = "저장된 실행 기록을 모두 삭제할까요?"
        alert.informativeText = "이 Mac의 접근 기록이 삭제됩니다. 작업과 저장된 워크플로는 유지됩니다."
        alert.addButton(withTitle:"삭제"); alert.addButton(withTitle:"취소")
        alert.buttons.first?.hasDestructiveAction = true
        alert.beginSheetModal(for:window) { [weak self] response in
            guard response == .alertFirstButtonReturn else { return }
            self?.deleteStoredRecords()
        }
    }
    private func deleteStoredRecords() {
        guard deleteRecordsButton.isEnabled else { return }
        deleteRecordsButton.isEnabled = false
        recordStatus.stringValue = "저장된 기록을 삭제하는 중…"
        recordStatus.isHidden = false
        queue.async {
            let result = Result { try self.store.deleteRecords() }
            DispatchQueue.main.async {
                switch result {
                case .success: self.recordStatus.stringValue = "저장된 기록을 삭제했어요."
                case .failure: self.recordStatus.stringValue = "일부 기록을 삭제하지 못했어요."
                }
                self.deleteRecordsButton.isEnabled = true
                self.refresh()
            }
        }
    }
    func snapshot(to directory: URL, settingsPage: Bool = false, flowsPage: Bool = false, memoryPage: Bool = false, size: NSSize = NSSize(width:1060,height:700)) throws {
        try FileManager.default.createDirectory(at:directory,withIntermediateDirectories:true)
        allRecords = try store.groups(); currentSettings = (try? store.preferences()) ?? HaejoPreferences(); applyFilter()
        navigate(settingsPage ? generalButton : flowsPage ? flowsButton : memoryPage ? memoryButton : historyButton)
        window?.setContentSize(size)
        guard let view = window?.contentView else { return }
        view.layoutSubtreeIfNeeded()
        table.reloadData(); view.layoutSubtreeIfNeeded()
        if !settingsPage && !flowsPage && !memoryPage { showDetail(filtered.first) }
        if flowsPage { flowPage.layoutDetail() }
        view.layoutSubtreeIfNeeded()
        func redraw(_ v: NSView) { v.needsDisplay = true; v.displayIfNeeded(); for child in v.subviews { redraw(child) } }
        redraw(view)
        if let bitmap = view.bitmapImageRepForCachingDisplay(in:view.bounds) {
            view.cacheDisplay(in:view.bounds,to:bitmap)
            try bitmap.representation(using:.png,properties:[:])?.write(to:directory.appendingPathComponent("app.png"))
        }
        let report: [String:Any] = ["record_count":allRecords.count,"visible_count":filtered.count,"settings_page":settingsPage,"width":view.bounds.width,"height":view.bounds.height]
        try JSONSerialization.data(withJSONObject:report,options:[.sortedKeys]).write(to:directory.appendingPathComponent("layout.json"))
    }
    func splitView(_ splitView: NSSplitView, shouldAdjustSizeOfSubview view: NSView) -> Bool {
        view === splitView.subviews.last
    }
    func splitView(_ splitView: NSSplitView, constrainMinCoordinate proposedMinimumPosition: CGFloat, ofSubviewAt dividerIndex: Int) -> CGFloat { 240 }
    func splitView(_ splitView: NSSplitView, constrainMaxCoordinate proposedMaximumPosition: CGFloat, ofSubviewAt dividerIndex: Int) -> CGFloat { min(380,splitView.bounds.width-300) }
    func windowDidResize(_ notification: Notification) { let record = rendered; rendered = nil; showDetail(record); if page == .flows { flowPage.layoutDetail() } }
    func windowWillClose(_ notification: Notification) {
        pickedByPerson = false
        #if HAEJO_LIVE
        clearLiveInput()
        #endif
        credentialCenter?.leavePage()
        timer?.invalidate()
        timer = nil
        onClose?()
    }
}

#if HAEJO_LIVE
private func activityLiveColor(_ light: NSColor, _ dark: NSColor) -> NSColor {
    NSColor(name: nil) { $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light }
}
/// Haejo's warm coral: a filled button (white title at 4.5:1 or better), tinted cards and accent text.
private let activityLiveButton = activityLiveColor(NSColor(srgbRed: 0.72, green: 0.25, blue: 0.08, alpha: 1),
                                                   NSColor(srgbRed: 0.80, green: 0.31, blue: 0.13, alpha: 1))
private let activityLiveWarmCard = activityLiveColor(NSColor(srgbRed: 1, green: 0.94, blue: 0.89, alpha: 1),
                                                     NSColor(srgbRed: 0.25, green: 0.17, blue: 0.12, alpha: 1))
private let activityLiveAccentText = activityLiveColor(NSColor(srgbRed: 168/255, green: 58/255, blue: 16/255, alpha: 1),
                                                       NSColor(srgbRed: 1, green: 150/255, blue: 110/255, alpha: 1))
private let activityLiveOn = activityLiveColor(NSColor(srgbRed: 0.98, green: 0.42, blue: 0.23, alpha: 0.16),
                                               NSColor(srgbRed: 0.98, green: 0.42, blue: 0.23, alpha: 0.24))
private let activityLiveOff = activityLiveColor(NSColor(white: 0, alpha: 0.06), NSColor(white: 1, alpha: 0.08))

/// The Live page: a passive host. It reads `liveSummary` and calls the hooks
/// only when the person clicks; nothing it shows is stored.
extension ActivityCenter {
    /// Typed drafts carry only the typed words (no window or screen), so the
    /// examples never point at "this" document or screen.
    private static let liveExampleTexts = ["회의 안건 세 줄로 정리해 줘", "이번 주 할 일 목록 만들어 줘", "감사 메일 초안 써 줘"]

    private func liveBox(_ fill: NSColor, radius: CGFloat = 14, padding: CGFloat = 18, vertical: CGFloat? = nil, _ content: NSView) -> NSBox {
        let box = NSBox()
        box.boxType = .custom; box.titlePosition = .noTitle; box.borderWidth = 0
        box.cornerRadius = radius; box.fillColor = fill; box.contentViewMargins = .zero
        let inner = NSView(); box.contentView = inner
        inner.addSubview(content); content.translatesAutoresizingMaskIntoConstraints = false
        let v = vertical ?? padding
        NSLayoutConstraint.activate([content.topAnchor.constraint(equalTo: inner.topAnchor, constant: v),
                                     content.leadingAnchor.constraint(equalTo: inner.leadingAnchor, constant: padding),
                                     content.trailingAnchor.constraint(equalTo: inner.trailingAnchor, constant: -padding),
                                     content.bottomAnchor.constraint(equalTo: inner.bottomAnchor, constant: -v)])
        return box
    }
    private func liveIconTitle(_ symbol: String, _ title: String) -> NSView {
        let icon = NSImageView(image: NSImage(systemSymbolName: symbol, accessibilityDescription: nil) ?? NSImage())
        icon.symbolConfiguration = .init(pointSize: 15, weight: .semibold)
        icon.contentTintColor = activityLiveAccentText
        icon.setAccessibilityElement(false)
        let label = activityLabel(title, 15, .semibold)
        let row = NSStackView(views: [icon, label]); row.spacing = 8; row.alignment = .centerY
        return row
    }
    private func liveActionCard(_ symbol: String, _ title: String, _ body: String, _ button: NSButton, fill: NSColor) -> NSBox {
        let text = activityLabel(body, 12, secondary: true)
        let spacer = NSView(); spacer.setContentHuggingPriority(.init(1), for: .vertical)
        let stack = NSStackView(views: [liveIconTitle(symbol, title), text, spacer, button])
        stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 8
        stack.setCustomSpacing(12, after: spacer)
        text.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        return liveBox(fill, padding: 16, stack)
    }

    private func buildLive() {
        let heading = activityLabel("Haejo 라이브", 26, .bold)
        heading.setAccessibilityIdentifier("haejo.live.heading")
        let badge = activityLabel("미리보기", 11, .semibold); badge.textColor = activityLiveAccentText
        let badgeBox = liveBox(activityLiveOn, radius: 8, padding: 7, vertical: 2, badge)
        badgeBox.setAccessibilityElement(false)
        let headingRow = NSStackView(views: [heading, badgeBox]); headingRow.alignment = .centerY; headingRow.spacing = 10
        let subtitle = activityLabel("말로 지금 쓰는 앱을 다루거나, 에이전트에게 바로 부탁하세요.", 13, secondary: true)

        for (button, id, symbol, action, primary) in [
            (liveStart, "haejo.live.start", "waveform", #selector(liveStartPressed), true),
            (liveAgent, "haejo.live.agent", "bubble.left.and.text.bubble.right", #selector(liveAgentPressed), false)] {
            button.target = self; button.action = action
            button.bezelStyle = .push; button.controlSize = .large
            button.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil); button.imagePosition = .imageLeading
            button.setAccessibilityIdentifier(id)
            if primary { button.bezelColor = activityLiveButton; button.font = .systemFont(ofSize: 13, weight: .semibold) }
        }
        liveStart.setAccessibilityHelp("지금 쓰던 앱 위에 라이브 패널을 열어요. 누르는 것만으로 듣기 시작하지 않아요.")
        liveAgent.setAccessibilityHelp("에이전트 패널을 열어요. 바로 보내기를 따로 켠 말 요청이 아니면 직접 눌러야 보내요.")
        let startCard = liveActionCard("macwindow.badge.plus", "지금 쓰는 앱과 함께",
            "앞에 있는 앱 위에 라이브 패널이 열려요. 말하기 버튼을 누르는 동안만 듣고, 처음엔 macOS가 마이크 허용을 물어요.",
            liveStart, fill: activityLiveWarmCard)
        let agentCard = liveActionCard("person.wave.2", "에이전트에게 말하기",
            "말이나 글로 부탁하면 에이전트 패널에 초안이 준비돼요. 바로 보내기를 따로 켜지 않았다면 직접 눌러야 보내요.",
            liveAgent, fill: .controlBackgroundColor)
        let hero = NSStackView(views: [startCard, agentCard])
        hero.orientation = .horizontal; hero.distribution = .fillEqually; hero.spacing = 14; hero.alignment = .top
        startCard.heightAnchor.constraint(equalTo: agentCard.heightAnchor).isActive = true

        // Typed request: prepared as a draft in the agent panel, never sent from here.
        liveInput.placeholderString = "에이전트에게 부탁할 내용을 적어 주세요"
        liveInput.delegate = self; liveInput.target = nil; liveInput.action = nil
        liveInput.font = .systemFont(ofSize: 13); liveInput.controlSize = .large
        liveInput.usesSingleLineMode = true; liveInput.lineBreakMode = .byTruncatingHead
        liveInput.cell?.isScrollable = true; liveInput.cell?.wraps = false
        liveInput.allowsEditingTextAttributes = false; liveInput.importsGraphics = false
        liveInput.setAccessibilityIdentifier("haejo.live.input")
        liveInput.setAccessibilityLabel("에이전트에게 부탁할 내용")
        liveInput.setAccessibilityHelp("Return이나 ‘초안 열기’는 에이전트 패널에 적은 글만 초안으로 열어요. 화면이나 창 내용은 넣지 않고 보내지도 않아요. 지금 창에 대해 부탁하려면 ‘라이브 시작’을 쓰세요. 최대 \(Self.liveDraftLimit)자.")
        liveInput.setContentHuggingPriority(.defaultLow, for: .horizontal)
        liveDraft.target = self; liveDraft.action = #selector(liveDraftPressed)
        liveDraft.bezelStyle = .push; liveDraft.controlSize = .large
        liveDraft.image = NSImage(systemSymbolName: "square.and.pencil", accessibilityDescription: nil); liveDraft.imagePosition = .imageLeading
        liveDraft.setAccessibilityIdentifier("haejo.live.draft")
        liveDraft.setAccessibilityHelp("적은 내용을 에이전트 패널의 초안으로 열어요. 보내지 않아요.")
        liveDraft.setContentCompressionResistancePriority(.required, for: .horizontal)
        let inputRow = NSStackView(views: [liveInput, liveDraft]); inputRow.spacing = 8; inputRow.alignment = .centerY
        let examplesLead = activityLabel("예시", 11, .semibold, secondary: true)
        examplesLead.setContentCompressionResistancePriority(.required, for: .horizontal)
        liveExamples = Self.liveExampleTexts.enumerated().map { index, text in
            let chip = NSButton(title: text, target: self, action: #selector(liveExamplePressed(_:)))
            chip.bezelStyle = .push; chip.controlSize = .small; chip.font = .systemFont(ofSize: 11)
            chip.tag = index
            chip.lineBreakMode = .byTruncatingTail
            chip.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            chip.setAccessibilityIdentifier("haejo.live.example.\(index + 1)")
            chip.setAccessibilityHelp("빈 입력 칸에 이 예시 글만 채워요. 화면 내용은 넣지 않고 아무것도 보내지 않아요.")
            return chip
        }
        let examples = NSStackView(views: [examplesLead as NSView] + liveExamples.map { $0 as NSView }); examples.spacing = 6; examples.alignment = .centerY
        examples.setClippingResistancePriority(.defaultLow, for: .horizontal)
        liveDraftStatus.stringValue = Self.liveDraftHint
        liveDraftStatus.setAccessibilityIdentifier("haejo.live.draft-status")
        let draftStack = NSStackView(views: [liveIconTitle("text.cursor", "글로 부탁하기"), inputRow, examples, liveDraftStatus])
        draftStack.orientation = .vertical; draftStack.alignment = .leading; draftStack.spacing = 8
        for view in [inputRow, examples, liveDraftStatus] { view.widthAnchor.constraint(equalTo: draftStack.widthAnchor).isActive = true }
        let draftCard = liveBox(.controlBackgroundColor, padding: 16, draftStack)

        // Current settings: the person's own choices, shown, never changed here.
        livePills = (0..<4).map { _ in
            let label = NSTextField(labelWithString: "")
            label.font = .systemFont(ofSize: 11, weight: .medium); label.lineBreakMode = .byTruncatingTail
            label.setContentCompressionResistancePriority(.defaultHigh, for: .horizontal)
            let pill = liveBox(activityLiveOff, radius: 9, padding: 9, vertical: 4, label)
            pill.setAccessibilityElement(false)
            return (pill, label)
        }
        let pills = NSStackView(views: livePills.map { $0.0 }); pills.spacing = 6; pills.alignment = .centerY
        pills.setClippingResistancePriority(.defaultLow, for: .horizontal)
        liveNotice.setAccessibilityIdentifier("haejo.live.summary")
        // The settings live in the agent panel; this opens it, it changes nothing itself.
        liveSettings.target = self; liveSettings.action = #selector(liveSettingsPressed)
        liveSettings.bezelStyle = .push; liveSettings.controlSize = .small; liveSettings.font = .systemFont(ofSize: 11)
        liveSettings.image = NSImage(systemSymbolName: "gearshape", accessibilityDescription: nil); liveSettings.imagePosition = .imageLeading
        liveSettings.setAccessibilityIdentifier("haejo.live.settings")
        liveSettings.setAccessibilityHelp("에이전트 패널을 열어요. 기본 에이전트와 바로 보내기는 그 패널에서만 바꿔요. 이 화면에서는 아무것도 바꾸지 않아요.")
        liveSettings.setContentCompressionResistancePriority(.required, for: .horizontal)
        liveSettings.setContentHuggingPriority(.required, for: .horizontal)
        let statusHeader = NSStackView(); statusHeader.spacing = 8; statusHeader.alignment = .centerY
        statusHeader.addView(liveIconTitle("slider.horizontal.3", "지금 설정"), in: .leading)
        statusHeader.addView(liveSettings, in: .trailing)
        let statusStack = NSStackView(views: [statusHeader, pills, liveNotice])
        statusStack.orientation = .vertical; statusStack.alignment = .leading; statusStack.spacing = 8
        for view in [statusHeader, liveNotice] { view.widthAnchor.constraint(equalTo: statusStack.widthAnchor).isActive = true }
        let statusCard = liveBox(.controlBackgroundColor, padding: 16, statusStack)

        let page = NSStackView(views: [headingRow, subtitle, hero, draftCard, statusCard])
        page.orientation = .vertical; page.alignment = .leading; page.spacing = 14
        page.setCustomSpacing(4, after: headingRow); page.setCustomSpacing(16, after: subtitle)
        for view in [subtitle, hero, draftCard, statusCard] { view.widthAnchor.constraint(equalTo: page.widthAnchor).isActive = true }
        livePane.addSubview(page); page.translatesAutoresizingMaskIntoConstraints = false
        let wide = page.widthAnchor.constraint(equalTo: livePane.widthAnchor); wide.priority = .defaultHigh
        NSLayoutConstraint.activate([page.topAnchor.constraint(equalTo: livePane.topAnchor),
                                     page.centerXAnchor.constraint(equalTo: livePane.centerXAnchor),
                                     page.widthAnchor.constraint(lessThanOrEqualTo: livePane.widthAnchor),
                                     page.widthAnchor.constraint(lessThanOrEqualToConstant: 860), wide,
                                     page.bottomAnchor.constraint(lessThanOrEqualTo: livePane.bottomAnchor)])
        livePane.setAccessibilityElement(true); livePane.setAccessibilityRole(.group); livePane.setAccessibilityLabel("Haejo 라이브")
        livePane.setAccessibilityIdentifier("haejo.live.page")
        pin(livePane, into: content)
        refreshLivePage()
    }

    func presentLive() {
        navigate(liveButton)
        bringForward()
    }
    /// Shows the Live page without bringing the window or app forward.
    func selectLivePage() { navigate(liveButton) }

    /// The agent panel's own pin or quick-send change. That panel never makes
    /// this window key, so this is the only re-read it gets: only while the
    /// Live page is the selected page (any other page, or a later visit, reads
    /// fresh on navigation). Re-reads the summary; typed text and the last
    /// draft note stay; nothing runs, nothing comes forward.
    func liveSettingsChanged() {
        guard page == .live, liveDraftStatus.superview != nil else { return }
        refreshLivePage()
    }

    /// Re-reads `liveSummary` and redraws the page; changes no setting and runs nothing.
    func refreshLivePage() {
        let s = liveSummary?() ?? (available: false, pinned: false, questions: false, save: false, tasks: false)
        liveAvailable = s.available
        updateLiveControls()
        let states: [(String, Bool, String, String)] = [
            ("기본 에이전트", s.pinned, "정함", "없음"),
            ("질문 바로 보내기", s.questions, "켬", "끔"),
            ("저장 요청 바로 보내기", s.save, "켬", "끔"),
            ("일반 작업 바로 보내기", s.tasks, "켬", "끔")]
        for ((pill, label), (name, on, yes, no)) in zip(livePills, states) {
            label.stringValue = "\(name) · \(on ? yes : no)"
            label.textColor = on ? activityLiveAccentText : .secondaryLabelColor
            pill.fillColor = on ? activityLiveOn : activityLiveOff
        }
        let spoken = states.map { "\($0.0) \($0.1 ? $0.2 : $0.3)" }.joined(separator: ", ")
        if s.available {
            liveNotice.stringValue = !s.pinned
                ? "기본 에이전트가 없어요. 에이전트 패널에서 고른 뒤 ‘기본으로 정하기’를 눌러요."
                : s.questions || s.save || s.tasks
                ? "켠 음성 요청은 2초 뒤 보내요. 에이전트 패널에서 취소할 수 있어요. 글은 초안으로만 열려요."
                : "바로 보내기가 모두 꺼져 직접 눌러야 보내요. 켜기는 에이전트 패널에서 해요."
            liveNotice.textColor = .secondaryLabelColor
        } else {
            liveNotice.stringValue = Self.liveUnavailable
            liveNotice.textColor = activityLiveAccentText
        }
        liveNotice.setAccessibilityLabel(spoken + ". " + liveNotice.stringValue)
    }

    private static let liveUnavailable = "지금은 라이브를 쓸 수 없어요. ‘권한·에이전트 연결’에서 Haejo 연결 상태를 확인해 주세요."
    private static let liveDraftHint = "글만 초안으로 열고 보내지 않아요. 지금 창에 대한 부탁은 ‘라이브 시작’으로."

    /// What is in the field right now, including an input method's unfinished syllable.
    private var liveText: String { (liveInput.currentEditor() as? NSTextView)?.string ?? liveInput.stringValue }
    /// The text a draft would carry and its length, counted the way the agent panel counts it.
    private var liveRequest: (text: String, length: Int) {
        let text = liveText.trimmingCharacters(in: .whitespacesAndNewlines)
        return (text, text.unicodeScalars.count)
    }

    /// Why a draft cannot open now, or nil when it can. The typed text is never touched.
    private var liveDraftBlock: (text: String, warn: Bool)? {
        let request = liveRequest
        if !liveAvailable {
            return (request.length == 0 ? "라이브를 쓸 수 없어 지금은 초안을 열 수 없어요."
                    : "라이브를 쓸 수 없어 지금은 초안을 열 수 없어요. 적은 내용은 그대로 둘게요.", true)
        }
        if onRequestAgentDraft == nil {
            return (request.length == 0 ? "지금은 초안을 열 수 없어요." : "지금은 초안을 열 수 없어요. 적은 내용은 그대로 둘게요.", true)
        }
        if request.length > Self.liveDraftLimit {
            return ("\(Self.liveDraftLimit)자까지 넘길 수 있어요. 지금 \(request.length)자예요.", true)
        }
        return nil
    }

    /// Enables each control from the last read settings, the wired hooks and
    /// the field (empty, blank, too long). Runs nothing and re-reads nothing.
    func updateLiveControls() {
        guard liveDraftStatus.superview != nil else { return }
        liveStart.isEnabled = liveAvailable && onStartLive != nil
        liveAgent.isEnabled = liveAvailable && onOpenAgent != nil
        liveSettings.isEnabled = liveAgent.isEnabled
        let block = liveDraftBlock
        let request = liveRequest
        liveDraft.isEnabled = block == nil && request.length > 0
        for button in [liveStart, liveAgent, liveSettings] { button.toolTip = button.isEnabled ? nil : Self.liveUnavailable }
        liveDraft.toolTip = liveDraft.isEnabled ? nil : block?.text ?? "부탁할 내용을 먼저 적어 주세요."
        // An example fills only a truly empty field, so it never replaces what
        // the person typed, even an unfinished syllable.
        let canFill = liveAvailable && onRequestAgentDraft != nil && liveText.isEmpty
        for chip in liveExamples { chip.isEnabled = canFill }
        let line: (text: String, warn: Bool) = block ?? liveDraftNote ?? (text: Self.liveDraftHint, warn: false)
        if liveDraftStatus.stringValue != line.text { liveDraftStatus.stringValue = line.text }
        liveDraftStatus.textColor = line.warn ? activityLiveAccentText : .secondaryLabelColor
    }

    @objc private func liveTextDidChange(_ notification: Notification) { liveInputChanged() }

    /// Any edit (typing, pasting, input-method composition) drops the last click's note.
    private func liveInputChanged() {
        liveDraftNote = nil
        updateLiveControls()
    }

    /// Forgets the typed request (window close, screen lock, sleep, session switch).
    @objc private func clearLiveInput() {
        liveInput.abortEditing()
        liveInput.stringValue = ""
        window?.fieldEditor(false, for: liveInput)?.undoManager?.removeAllActions()
        liveInputChanged()
    }

    @objc private func liveStartPressed() {
        refreshLivePage()
        guard liveAvailable, let start = onStartLive else { return }
        start()
    }
    @objc private func liveAgentPressed() {
        refreshLivePage()
        guard liveAvailable, let open = onOpenAgent else { return }
        open()
    }
    /// The settings button opens the same agent panel; it changes no setting here.
    @objc private func liveSettingsPressed() { liveAgentPressed() }
    @objc private func liveExamplePressed(_ sender: NSButton) {
        refreshLivePage()
        guard liveAvailable, onRequestAgentDraft != nil, liveText.isEmpty,
              Self.liveExampleTexts.indices.contains(sender.tag) else { return }
        liveInput.stringValue = Self.liveExampleTexts[sender.tag]
        window?.makeFirstResponder(liveInput)
        (liveInput.currentEditor() as? NSTextView)?.moveToEndOfDocument(nil)
        liveInputChanged()
    }
    @objc private func liveDraftPressed() {
        // A click does not end an input-method composition; keep what is shown.
        if let editor = liveInput.currentEditor() as? NSTextView, editor.hasMarkedText() {
            editor.unmarkText(); editor.inputContext?.discardMarkedText()
        }
        refreshLivePage()
        let request = liveRequest
        func say(_ message: String, warn: Bool) {
            liveDraftNote = (message, warn)
            updateLiveControls()
            NSAccessibility.post(element: liveDraftStatus, notification: .announcementRequested,
                                 userInfo: [.announcement: message, .priority: NSAccessibilityPriorityLevel.high.rawValue])
        }
        if let block = liveDraftBlock { return say(block.text, warn: block.warn) }
        guard request.length > 0 else { return say("부탁할 내용을 먼저 적어 주세요.", warn: true) }
        guard let draft = onRequestAgentDraft else { return }
        if draft(request.text) {
            clearLiveInput()
            say("에이전트 패널에 초안을 열었어요. 확인한 뒤 직접 보내 주세요.", warn: false)
        } else {
            say("초안을 열지 못했어요. 에이전트 패널을 확인한 뒤 다시 눌러 주세요. 적은 내용은 그대로 둘게요.", warn: true)
        }
    }

    /// Return in the request field opens a draft; while an input method is
    /// composing, Return belongs to the input method.
    func control(_ control: NSControl, textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
        guard control === liveInput, commandSelector == #selector(NSResponder.insertNewline(_:)) else { return false }
        if textView.hasMarkedText() { return false }
        liveDraftPressed()
        return true
    }

    func windowDidBecomeKey(_ notification: Notification) {
        if page == .live { refreshLivePage() }
    }
}
#endif

// Loaded only when the person opens credential management. No credential
// values enter command arguments, metadata previews or activity receipts.
final class CredentialPlanDrop: NSView {
    var receive: ((URL) -> Void)?
    override init(frame:NSRect) { super.init(frame:frame); registerForDraggedTypes([.fileURL]) }
    required init?(coder:NSCoder) { nil }
    override func draggingEntered(_ sender:NSDraggingInfo) -> NSDragOperation { .copy }
    override func performDragOperation(_ sender:NSDraggingInfo) -> Bool {
        guard let urls=sender.draggingPasteboard.readObjects(forClasses:[NSURL.self],options:[.urlReadingFileURLsOnly:true]) as? [URL],urls.count==1 else {return false}
        receive?(urls[0]);return true
    }
}

private final class CredentialProviderPicker: NSPopUpButton {
    var moveFocus: ((Bool) -> Bool)?

    override func keyDown(with event: NSEvent) {
        let key = event.charactersIgnoringModifiers
        let flags = event.modifierFlags
        if (key == "\t" || key == "\u{19}"),
           flags.intersection([.command, .control, .option]).isEmpty,
           moveFocus?(flags.contains(.shift)) == true { return }
        super.keyDown(with: event)
    }
}

final class CredentialCenter: NSObject, NSTextFieldDelegate {
    let view = NSView()
    typealias Runner = ([String],Data?) throws -> [String:Any]
    private let runner:Runner
    private let queue=DispatchQueue(label:"open330.haejo.credential-settings",qos:.userInitiated)
    private let providerName=NSTextField(string:"")
    private let provider = CredentialProviderPicker(frame: .zero, pullsDown: false)
    private let providers=NSPopUpButton(frame:.zero,pullsDown:false)
    private var vaults:[String:[String:Any]]=[:]
    private let server=NSTextField(string:"")
    private let executable=NSTextField(string:"")
    private let sessionFile=NSTextField(string:"")
    private let grants=NSPopUpButton(frame:.zero,pullsDown:false)
    private let grantName=NSTextField(string:"")
    private let level=NSPopUpButton(frame:.zero,pullsDown:false)
    private let preview = activityLabel("", 13, secondary: true)
    private let grantDetails = activityLabel("등록된 위임을 확인하는 중…", 12, secondary: true)
    private let itemName=NSTextField(string:"")
    private let secret=NSSecureTextField(string:"")
    private let secretHint = activityLabel("", 12, secondary: true)
    private let status = activityLabel("", 12, secondary: true)
    private var buttons:[NSButton]=[]
    private var scopes:[String:[String:Any]]=[:]
    private var planURL:URL?
    private var reviewDigest:String?
    private var busy=false
    private var savePlan:NSButton!
    private let reviewedPlanFields = NSStackView()
    private var revokeButton: NSButton!
    private var grantControls: NSStackView!
    private var saveSecretButton: NSButton!
    private var sectionViews: [ActivityCard] = []
    private let toolbar = NSStackView()
    private let scroll = NSScrollView()
    private let document = ActivityDocumentStack()
    private var bitwardenRows: [NSView] = []

    init(runner:Runner?=nil) {
        let launcher=Bundle.main.resourceURL?.appendingPathComponent("runtime/launcher/haejo")
        self.runner=runner ?? { args,input in
            guard let launcher,FileManager.default.isExecutableFile(atPath:launcher.path) else {throw NSError(domain:"HaejoCredentials",code:1)}
            let process=Process();process.executableURL=launcher;process.arguments=["auth"]+args
            let output=Pipe();process.standardOutput=output;process.standardError=FileHandle.nullDevice
            let pipe=input == nil ? nil : Pipe();process.standardInput=pipe ?? FileHandle.nullDevice as Any
            try process.run()
            if let input,let pipe {try pipe.fileHandleForWriting.write(contentsOf:input);try pipe.fileHandleForWriting.close()}
            let data=output.fileHandleForReading.readDataToEndOfFile();process.waitUntilExit()
            guard data.count<=1_048_576,let result=try JSONSerialization.jsonObject(with:data) as? [String:Any] else {throw NSError(domain:"HaejoCredentials",code:2)}
            return result
        }
        super.init()
        build()
    }
    private func row(_ title:String,_ field:NSView)->NSView {
        let label=activityLabel(title,12,.medium);label.widthAnchor.constraint(equalToConstant:130).isActive=true
        if let control = field as? NSControl {
            control.setAccessibilityLabel(title)
        } else if let pathControls = field as? NSStackView {
            pathControls.arrangedSubviews.first?.setAccessibilityLabel(title)
            pathControls.arrangedSubviews.last?.setAccessibilityLabel("\(title) 선택")
        }
        let stack=NSStackView(views:[label,field]);stack.spacing=12
        field.widthAnchor.constraint(equalToConstant: 350).isActive = true
        field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        return stack
    }
    private func action(_ title:String,_ selector:Selector)->NSButton {
        let button=NSButton(title:title,target:self,action:selector);button.bezelStyle = .rounded;buttons.append(button);return button
    }
    private func section(_ title: String, _ controls: [NSView]) -> ActivityCard {
        let heading = activityLabel(title, 16, .semibold)
        let card = ActivityCard(views: [heading] + controls)
        card.orientation = .vertical
        card.alignment = .leading
        card.spacing = 10
        card.edgeInsets = NSEdgeInsets(top: 18, left: 20, bottom: 18, right: 20)
        card.wantsLayer = true
        card.layer?.cornerRadius = 12
        for field in card.arrangedSubviews.compactMap({ $0 as? NSTextField }) {
            field.widthAnchor.constraint(lessThanOrEqualTo: card.widthAnchor, constant: -40).isActive = true
        }
        return card
    }

    private func build() {
        providerName.delegate = self
        server.delegate = self
        provider.addItems(withTitles:["macOS Keychain","Bitwarden / Vaultwarden"])
        provider.target=self;provider.action=#selector(providerChanged)
        providers.target=self;providers.action=#selector(selectProvider)
        providers.addItem(withTitle: "새 연결")
        providerName.placeholderString="예: work";server.placeholderString="https://vault.example.com"
        executable.placeholderString="선택 사항 · bw 실행 파일의 절대 경로"
        sessionFile.placeholderString="선택 사항 · 기존 인증 세션 파일의 절대 경로"
        grantName.placeholderString="예: work-login";itemName.placeholderString="예: work-password"
        level.addItems(withTitles:["파일에 지정된 수준", "입력만 허용 (제출 안 함)"])
        bitwardenRows = [
            row("Vault 서버", server),
            row("실행 파일", NSStackView(views: [executable, action("선택…", #selector(chooseExecutable))])),
            row("세션 파일", NSStackView(views: [sessionFile, action("선택…", #selector(chooseSession))]))
        ]
        let registerConnection = action("연결 등록·수정", #selector(registerProvider))
        provider.moveFocus = { [weak self, weak registerConnection] backwards in
            guard let self else { return false }
            let next: NSControl?
            if backwards { next = self.providerName }
            else if self.server.isEnabled { next = self.server }
            else { next = registerConnection }
            guard let next, next.isEnabled else { return false }
            return self.provider.window?.makeFirstResponder(next) == true
        }
        let connection = section("Vault 연결", [
            activityLabel("연결 이름은 에이전트가 위임을 만들 때 사용합니다.", 12, secondary: true),
            row("등록된 연결", providers), row("연결 이름", providerName), row("보관 방식", provider)
        ] + bitwardenRows + [registerConnection])
        let drop=CredentialPlanDrop(frame:.zero);drop.heightAnchor.constraint(equalToConstant:48).isActive=true
        drop.wantsLayer=true;drop.layer?.cornerRadius=10
        drop.layer?.borderWidth=1;drop.layer?.borderColor=NSColor.separatorColor.cgColor
        let dropLabel=activityLabel("위임 JSON 파일을 여기에 끌어놓기",13,secondary:true)
        drop.addSubview(dropLabel);dropLabel.translatesAutoresizingMaskIntoConstraints=false
        NSLayoutConstraint.activate([dropLabel.centerXAnchor.constraint(equalTo:drop.centerXAnchor),dropLabel.centerYAnchor.constraint(equalTo:drop.centerYAnchor)])
        drop.receive={ [weak self] url in self?.review(url) }
        grants.target=self;grants.action=#selector(grantChanged)
        grants.setAccessibilityLabel("등록된 로그인 위임")
        revokeButton = action("선택한 위임 취소", #selector(revoke))
        revokeButton.isEnabled = false
        let manage = NSStackView(views: [grants, revokeButton])
        manage.spacing = 10
        manage.isHidden = true
        grantControls = manage
        savePlan=action("검토한 위임 저장",#selector(registerGrant));savePlan.isEnabled=false
        preview.preferredMaxLayoutWidth = 640
        preview.maximumNumberOfLines = 4
        preview.isHidden = true
        reviewedPlanFields.orientation = .vertical
        reviewedPlanFields.alignment = .leading
        reviewedPlanFields.spacing = 10
        grantName.delegate = self
        for control in [row("위임 이름 (필수)", grantName), row("허용 수준", level), savePlan!] {
            reviewedPlanFields.addArrangedSubview(control)
        }
        reviewedPlanFields.isHidden = true
        grantDetails.preferredMaxLayoutWidth = 640
        grantDetails.maximumNumberOfLines = 3
        let delegation = section("앱·사이트별 로그인 위임", [manage, grantDetails,
            action("위임 파일 가져오기…", #selector(choosePlan)), row("위임 파일", drop), preview, reviewedPlanFields])
        reviewedPlanFields.widthAnchor.constraint(equalTo: delegation.widthAnchor, constant: -40).isActive = true
        itemName.delegate = self
        secret.delegate = self
        saveSecretButton = action("Keychain에 저장", #selector(storeSecret))
        let local = section("로컬 인증 정보", [
            activityLabel("이 Mac의 Keychain에 저장합니다. 위임에서 항목 이름을 참조하세요.", 12, secondary: true),
            row("항목 이름 (필수)", itemName), row("비밀값 (필수)", secret), secretHint, saveSecretButton
        ])
        sectionViews = [connection, delegation, local]
        for (index, title) in ["연결", "로그인 위임", "로컬 인증 정보"].enumerated() {
            let jump = NSButton(title: title, target: self, action: #selector(jumpToSection(_:)))
            jump.bezelStyle = .rounded
            jump.tag = index
            jump.setAccessibilityLabel("\(title) 섹션으로 이동")
            toolbar.addArrangedSubview(jump)
        }
        toolbar.addArrangedSubview(NSView())
        toolbar.addArrangedSubview(action("목록 새로고침", #selector(reload)))
        toolbar.alignment = .centerY
        toolbar.spacing = 8
        document.orientation = .vertical
        document.alignment = .leading
        document.spacing = 14
        document.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 16, right: 0)
        for card in sectionViews {
            document.addArrangedSubview(card)
            card.widthAnchor.constraint(equalTo: document.widthAnchor).isActive = true
        }
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.scrollerStyle = .legacy
        scroll.autohidesScrollers = false
        document.translatesAutoresizingMaskIntoConstraints = false
        scroll.documentView = document
        document.widthAnchor.constraint(equalTo: scroll.contentView.widthAnchor).isActive = true
        status.maximumNumberOfLines = 3
        let divider = NSBox()
        divider.boxType = .separator
        for subview in [toolbar, scroll, divider, status] {
            view.addSubview(subview)
            subview.translatesAutoresizingMaskIntoConstraints = false
        }
        NSLayoutConstraint.activate([
            toolbar.topAnchor.constraint(equalTo: view.topAnchor),
            toolbar.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            toolbar.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            scroll.topAnchor.constraint(equalTo: toolbar.bottomAnchor, constant: 12),
            scroll.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            divider.topAnchor.constraint(equalTo: scroll.bottomAnchor),
            divider.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            divider.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            status.topAnchor.constraint(equalTo: divider.bottomAnchor, constant: 8),
            status.leadingAnchor.constraint(equalTo: divider.leadingAnchor),
            status.trailingAnchor.constraint(equalTo: divider.trailingAnchor),
            status.bottomAnchor.constraint(equalTo: view.bottomAnchor, constant: -4)
        ])
        providerChanged()
        updateSecretButton()
    }

    @objc private func jumpToSection(_ sender: NSButton) {
        view.layoutSubtreeIfNeeded()
        let section = sectionViews[sender.tag]
        for card in sectionViews { card.isJumpDestination = card === section }
        let frame = section.convert(section.bounds, to: document)
        let clip = scroll.contentView
        let remaining = document.bounds.height - frame.minY - document.edgeInsets.bottom
        let bottom = max(16, clip.bounds.height - remaining)
        document.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: bottom, right: 0)
        document.layoutSubtreeIfNeeded()
        document.setFrameSize(NSSize(width: document.frame.width, height: document.fittingSize.height))
        clip.scroll(to: NSPoint(x: clip.bounds.minX, y: frame.minY))
        scroll.reflectScrolledClipView(clip)
        if let title = (section.arrangedSubviews.first as? NSTextField)?.stringValue {
            NSAccessibility.post(element: view, notification: .announcementRequested,
                userInfo: [.announcement: "\(title) 섹션", .priority: NSAccessibilityPriorityLevel.medium.rawValue])
        }
    }

    func leavePage() {
        for card in sectionViews { card.isJumpDestination = false }
        document.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 16, right: 0)
        clearSecret()
    }

    private func editingValue(_ field: NSTextField) -> String {
        field.currentEditor()?.string ?? field.stringValue
    }

    private func updateSecretButton() {
        let name = editingValue(itemName).trimmingCharacters(in: .whitespacesAndNewlines)
        let length = editingValue(secret).utf8.count
        saveSecretButton.isEnabled = !busy && !name.isEmpty && (1...16384).contains(length)
        if length > 16384 {
            secretHint.stringValue = "비밀값은 16KB 이하로 입력하세요."
        } else if name.isEmpty || length == 0 {
            secretHint.stringValue = "항목 이름과 비밀값을 입력하면 저장할 수 있습니다."
        } else {
            secretHint.stringValue = "저장하면 이 Mac의 Keychain에 추가하거나 같은 이름의 항목을 업데이트합니다."
        }
    }

    private func updatePlanButton() {
        let name = editingValue(grantName).trimmingCharacters(in: .whitespacesAndNewlines)
        savePlan.isEnabled = !busy && reviewDigest != nil && !name.isEmpty
    }

    func controlTextDidChange(_ notification: Notification) {
        updateSecretButton()
        updatePlanButton()
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
        if commandSelector == #selector(NSStandardKeyBindingResponding.insertTab(_:)) {
            if control === itemName { return control.window?.makeFirstResponder(secret) == true }
            if control === providerName { return control.window?.makeFirstResponder(provider) == true }
        }
        if commandSelector == #selector(NSStandardKeyBindingResponding.insertBacktab(_:)) {
            if control === secret { return control.window?.makeFirstResponder(itemName) == true }
            if control === server { return control.window?.makeFirstResponder(provider) == true }
        }
        return false
    }

    func clearSecret() {
        secret.currentEditor()?.string = ""
        secret.abortEditing()
        secret.stringValue = ""
        updateSecretButton()
    }
    private func call(_ args: [String], input: Data? = nil, feedback: String? = nil, announce: Bool = true,
                      onFailure: ((String) -> Void)? = nil, done: @escaping ([String: Any]) -> Void) {
        guard !busy else { return }
        busy = true
        buttons.forEach { $0.isEnabled = false }
        if announce { status.stringValue = feedback.map { "\($0) 목록을 갱신하는 중…" } ?? "처리 중…" }
        queue.async { [weak self] in
            guard let self else {return}
            let result=(try? self.runner(args,input)) ?? ["ok":false,"error":"credential_configuration_invalid"]
            DispatchQueue.main.async {
                self.busy = false
                self.buttons.forEach { $0.isEnabled = true }
                self.updatePlanButton()
                self.revokeButton.isEnabled = self.grants.selectedItem != nil
                self.updateSecretButton()
                if let code = result["error"] as? String {
                    let message = activityErrorMessage(code)
                    self.status.stringValue = feedback.map { "\($0) 목록을 갱신하지 못했습니다. \(message)" } ?? message
                    onFailure?(message)
                    return
                }
                if announce { self.status.stringValue = feedback ?? "완료했습니다." }
                done(result)
            }
        }
    }
    @objc private func providerChanged() {
        let isBitwarden = provider.indexOfSelectedItem == 1
        for row in bitwardenRows { row.isHidden = !isBitwarden }
        for field in [server, executable, sessionFile] { field.isEnabled = isBitwarden }
    }
    @objc private func selectProvider() {
        let name = providers.titleOfSelectedItem ?? ""
        let config = vaults[name]
        providerName.stringValue = config == nil ? "" : name
        provider.selectItem(at: config?["kind"] as? String == "bitwarden" ? 1 : 0)
        server.stringValue = config?["server"] as? String ?? ""
        executable.stringValue = config?["executable"] as? String ?? ""
        sessionFile.stringValue = config?["session_file"] as? String ?? ""
        providerChanged()
    }
    private func choosePath(_ field:NSTextField) {
        let picker=NSOpenPanel();picker.canChooseDirectories=false;picker.allowsMultipleSelection=false
        guard let window = view.window else { return }
        picker.beginSheetModal(for:window) {response in if response == .OK,let url=picker.url {field.stringValue=url.path}}
    }
    @objc private func chooseExecutable() {choosePath(executable)}
    @objc private func chooseSession() {choosePath(sessionFile)}
    @objc private func registerProvider() {
        let name = providerName.stringValue
        let verb = vaults[name] == nil ? "등록" : "수정"
        var args = ["vault", name]
        if provider.indexOfSelectedItem==0 {args.append("--keychain")}
        else {
            args += ["--bitwarden",server.stringValue]
            if !executable.stringValue.isEmpty {args += ["--executable",executable.stringValue]}
            if !sessionFile.stringValue.isEmpty {args += ["--session-file",sessionFile.stringValue]}
        }
        call(args) { [weak self] _ in
            self?.reloadLists(selectProvider: name, feedback: "‘\(name)’ 연결을 \(verb)했습니다.")
        }
    }
    @objc private func choosePlan() {
        let picker=NSOpenPanel();picker.canChooseDirectories=false;picker.allowsMultipleSelection=false;picker.allowedFileTypes=["json"]
        guard let window = view.window else { return }
        picker.beginSheetModal(for:window) { [weak self] response in if response == .OK,let url=picker.url {self?.review(url)} }
    }
    private func resetPlanReview() {
        planURL = nil
        reviewDigest = nil
        savePlan.isEnabled = false
        grantName.stringValue = ""
        level.selectItem(at: 0)
        reviewedPlanFields.isHidden = true
        preview.isHidden = true
    }

    private func review(_ url: URL) {
        guard !busy else { return }
        resetPlanReview()
        preview.stringValue = "위임 파일을 검토하는 중입니다…"
        preview.isHidden = false
        call(["inspect", url.path], onFailure: { [weak self] message in
            self?.preview.stringValue = message
        }) { [weak self] info in
            guard let self else { return }
            guard let digest = info["review_digest"] as? String, !digest.isEmpty else {
                self.status.stringValue = "위임 파일을 검토하지 못했습니다."
                self.preview.stringValue = "위임 파일을 다시 가져오세요."
                return
            }
            self.planURL = url
            self.reviewDigest = digest
            self.preview.stringValue = """
                앱: \(info["target"] as? String ?? "")
                사이트: \(info["origin"] as? String ?? "이 앱의 기본 화면") · 수준: \(info["level"] as? String ?? "") · \(info["stages"] as? Int ?? 1)단계
                계정 확인: \((info["account_check"] as? Bool) == true ? "설정됨" : "미설정")
                """
            self.grantName.stringValue = url.deletingPathExtension().lastPathComponent
            self.reviewedPlanFields.isHidden = false
            self.updatePlanButton()
        }
    }
    @objc private func registerGrant() {
        updatePlanButton()
        guard savePlan.isEnabled, let url = planURL, let digest = reviewDigest else { return }
        let name = editingValue(grantName)
        var args = ["grant", name, url.path, "--yes", "--review-digest", digest]
        if level.indexOfSelectedItem == 1 { args.append("--fill-only") }
        call(args) { [weak self] _ in
            guard let self else { return }
            self.resetPlanReview()
            self.reloadLists(selectGrant: name, feedback: "‘\(name)’ 위임을 저장했습니다.")
        }
    }
    @objc func reload() { reloadLists() }
    func loadLists() { reloadLists(announce: false) }

    private func reloadLists(selectProvider preferredProvider: String? = nil,
                             selectGrant preferredGrant: String? = nil, feedback: String? = nil, announce: Bool = true) {
        call(["list", "--vaults"], feedback: feedback, announce: announce, onFailure: { [weak self] _ in
            self?.showListErrorIfUnavailable()
        }) { [weak self] info in
            guard let self else { return }
            guard let vaults = info["vaults"] as? [String: [String: Any]],
                  let scopes = info["scopes"] as? [String: [String: Any]],
                  let grants = info["grants"] as? [String] else {
                self.status.stringValue = [feedback, "목록을 읽지 못했습니다. 새로고침해 주세요."].compactMap { $0 }.joined(separator: " ")
                self.showListErrorIfUnavailable()
                return
            }
            let providerSelection = preferredProvider ?? self.providers.titleOfSelectedItem
            let grantSelection = preferredGrant ?? self.grants.titleOfSelectedItem
            self.vaults = vaults
            self.scopes = scopes
            self.providers.removeAllItems()
            self.providers.addItems(withTitles: ["새 연결"] + vaults.keys.sorted())
            if let providerSelection, self.providers.item(withTitle: providerSelection) != nil {
                self.providers.selectItem(withTitle: providerSelection)
                if preferredProvider != nil { self.selectProvider() }
            } else {
                self.providers.selectItem(at: 0)
            }

            self.grants.removeAllItems()
            self.grants.addItems(withTitles: grants.sorted())
            if let grantSelection, self.grants.item(withTitle: grantSelection) != nil {
                self.grants.selectItem(withTitle: grantSelection)
            } else if !grants.isEmpty {
                self.grants.selectItem(at: 0)
            }
            self.grantChanged()
            if announce && feedback == nil { self.status.stringValue = "목록을 새로고침했습니다." }
        }
    }
    private func showListErrorIfUnavailable() {
        if grantControls.isHidden {
            grantDetails.stringValue = "위임 목록을 읽지 못했습니다. 상단의 목록 새로고침을 눌러 다시 시도하세요."
        }
    }

    @objc private func grantChanged() {
        let hasGrants = grants.numberOfItems > 0
        grantControls.isHidden = !hasGrants
        revokeButton.isEnabled = !busy && grants.selectedItem != nil
        guard let name = grants.titleOfSelectedItem, let info = scopes[name] else {
            grantDetails.stringValue = "등록된 위임이 없습니다. 위임 파일을 가져와 시작하세요."
            return
        }
        if let code=info["error"] as? String {grantDetails.stringValue=activityErrorMessage(code);return}
        grantDetails.stringValue="\(info["target"] as? String ?? "") · \(info["origin"] as? String ?? "기본 앱 화면")\n\(info["level"] as? String ?? "사용 불가") · 계정 확인 \((info["account_check"] as? Bool)==true ? "설정됨" : "미설정")"
    }
    @objc private func revoke() {
        guard let name = grants.titleOfSelectedItem else { return }
        call(["revoke", name]) { [weak self] _ in
            self?.reloadLists(feedback: "‘\(name)’ 위임을 취소했습니다.")
        }
    }
    @objc private func storeSecret() {
        guard !busy else {return}
        updateSecretButton()
        guard saveSecretButton.isEnabled else { return }
        let name = editingValue(itemName)
        let data = (editingValue(secret) + "\n").data(using: .utf8)
        clearSecret()
        call(["put", name],input:data) { [weak self] _ in self?.status.stringValue="Keychain에 저장했습니다. 비밀값은 에이전트에게 전달되지 않았습니다." }
    }
}

// MARK: - Saved flows

struct FlowVerificationCheck: Equatable {
    let kind: String
    let predicates: [String]

    init?(_ data: [String: Any]) {
        guard let kind = data["kind"] as? String else { return nil }
        self.kind = kind
        predicates = data["predicates"] as? [String] ?? []
    }

    var description: String? {
        guard let title = ["postcondition": "동작 후 결과", "expect": "읽은 값", "until": "대기 조건",
                           "skip_if": "건너뛰기 조건", "ready_when": "실행 준비 조건"][kind] else { return nil }
        let names = ["equals": "일치", "contains": "포함", "exists": "존재 여부",
                     "absent": "사라짐", "absent_role": "요소 유형 없음", "all_of": "여러 조건 모두"]
        let conditions = predicates.compactMap { names[$0] }
        return conditions.isEmpty ? title : title + " (" + conditions.joined(separator: "·") + ")"
    }
}

/// One saved flow as `haejo flows --json` / `haejo flows show --json` report it.
struct FlowStepSummary: Equatable {
    var index = 0, action = "", label = "", policy = "", reason = ""
    var consequential = false
    var verification: [FlowVerificationCheck] = []
    var allowsUnverified = false
    var actionTitle: String {
        ["click":"클릭","double_click":"두 번 클릭","set_value":"입력","type_text":"입력","press_key":"키 입력",
         "menu":"메뉴","secondary_action":"보조 동작","scroll":"스크롤","select_option":"항목 선택","read":"읽기",
         "decide":"판단","close_menu":"메뉴 닫기","status_item":"메뉴바 아이콘","reopen_window":"창 다시 열기",
         "prepare_window":"작업 창 선택","drag":"드래그","upload":"파일 첨부","wait":"기다리기"][action] ?? action
    }
}

struct FlowReadiness: Equatable {
    let status: String
    let reason: String
    let targetState: String

    init?(_ value: Any?) {
        guard let data = value as? [String: Any], let status = data["status"] as? String else { return nil }
        self.status = status
        reason = data["reason"] as? String ?? ""
        targetState = data["target_state"] as? String ?? "unknown"
    }

    var explanation: String {
        switch reason {
        case "screen_locked": return "화면이 잠겨 있어요. 이 Mac의 잠금을 해제한 뒤 실행하세요."
        case "console_unavailable", "workspace_unavailable": return "화면 세션을 확인할 수 없어요. 이 Mac의 화면에 로그인했는지 확인하세요."
        case "app_not_found": return "대상 앱을 찾지 못했어요. 설치 상태를 확인하세요."
        case "app_name_unresolved": return "이 이름으로 실행 중인 앱을 찾지 못했어요. 대상 앱을 열어 주세요."
        case "app_resolution_ambiguous": return "대상 앱이 여러 개여서 실행할 앱을 미리 확인할 수 없어요."
        case "parameterized_target": return "입력값에 따라 대상 앱이 정해집니다."
        default: break
        }
        if status == "available" {
            return targetState == "running" ? "대상 앱이 실행 중이고 화면 세션을 사용할 수 있어요."
                : "대상 앱이 설치되어 있고 화면 세션을 사용할 수 있어요."
        }
        if status == "blocked" { return "지금은 실행할 수 없어요. 대상 앱과 화면 상태를 확인하세요." }
        return "실행 전에 대상 앱과 화면 상태를 모두 확인할 수 없어요."
    }
}

struct FlowSummary: Equatable {
    var name = "", target = "", source = "user", path = ""
    var contentDigest = ""
    var editable = false, ok = false, shadowed = false
    var error = "", detail = ""
    var params: [(String, String?)] = []
    var intents: [String] = []
    var stepCount = 0, consequential = 0, decisions = 0
    var steps: [FlowStepSummary] = []
    var readiness: FlowReadiness?
    static func == (a: FlowSummary, b: FlowSummary) -> Bool {
        a.matches(b) && a.readiness == b.readiness
    }
    func matches(_ b: FlowSummary) -> Bool {
        let a = self
        return a.name == b.name && a.path == b.path && a.contentDigest == b.contentDigest && a.ok == b.ok && a.target == b.target && a.intents == b.intents
            && a.params.map { $0.0 } == b.params.map { $0.0 } && a.params.map { $0.1 } == b.params.map { $0.1 }
            && a.steps == b.steps && a.editable == b.editable && a.error == b.error
            && a.source == b.source && a.shadowed == b.shadowed && a.detail == b.detail
            && a.stepCount == b.stepCount && a.consequential == b.consequential && a.decisions == b.decisions
    }
    init(name: String) { self.name = name }
    init?(_ o: [String: Any]) {
        guard let name = o["name"] as? String, !name.isEmpty else { return nil }
        self.name = name
        target = o["target"] as? String ?? ""; source = o["source"] as? String ?? "user"; path = o["path"] as? String ?? ""
        contentDigest = o["content_sha256"] as? String ?? ""
        editable = (o["editable"] as? Bool) == true; ok = (o["ok"] as? Bool) == true
        shadowed = (o["shadowed_by_builtin"] as? Bool) == true
        error = o["error"] as? String ?? ""; detail = o["detail"] as? String ?? ""
        if let p = o["params"] as? [String: Any] {
            params = p.keys.sorted().map { key in
                let v = p[key]
                if v == nil || v is NSNull { return (key, nil) }
                if let n = v as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID() { return (key, n.boolValue ? "true" : "false") }
                return (key, "\(v!)")
            }
        }
        intents = o["intents"] as? [String] ?? []
        stepCount = activityInteger(o["step_count"]) ?? 0
        consequential = activityInteger(o["consequential_steps"]) ?? 0
        decisions = activityInteger(o["decisions"]) ?? 0
        readiness = FlowReadiness(o["readiness"])
        steps = (o["steps"] as? [[String: Any]] ?? []).map { s in
            let verification = s["verification"] as? [String: Any]
            let checks = (verification?["checks"] as? [[String: Any]])?.compactMap(FlowVerificationCheck.init) ?? []
            return FlowStepSummary(index: activityInteger(s["index"]) ?? 0, action: s["action"] as? String ?? "",
                            label: s["label"] as? String ?? "", policy: s["policy"] as? String ?? "",
                            reason: s["policy_reason"] as? String ?? "", consequential: (s["consequential"] as? Bool) == true,
                            verification: checks, allowsUnverified: (verification?["unverified_ok"] as? Bool) == true)
        }
    }
    var appName: String {
        ["com.apple.TextEdit":"TextEdit", "com.apple.finder":"Finder", "com.apple.calculator":"계산기",
         "com.apple.Safari":"Safari", "com.google.Chrome":"Chrome", "com.apple.mail":"Mail", "com.apple.iCal":"캘린더"][target] ?? target
    }
}

private func flowErrorMessage(_ code: String, _ detail: String = "") -> String {
    let known = ["flow_not_found":"저장된 Flow를 찾지 못했어요. 새로고침해 주세요.",
     "flow_read_only":"앱에 포함된 Flow는 바꿀 수 없어요.",
     "flow_exists":"같은 이름의 Flow가 이미 있어요.",
     "invalid_name":"이름에는 글자·숫자·밑줄(_)·하이픈(-)만 쓸 수 있어요(최대 80자).",
     "unknown_parameter":"이 Flow에 없는 입력값이에요.",
     "invalid_parameter_value":"입력값 형식을 확인하세요.",
     "invalid_intents":"요청 문장의 {{이름}}은 이 Flow의 입력값이어야 해요.",
     "invalid_flow":"저장하면 Flow를 읽을 수 없게 되어 바꾸지 않았어요.",
     "legacy_schema":"이전 형식(schema 1)의 Flow예요. 변환한 뒤 사용할 수 있어요.",
     "corrupt_flow":"Flow 파일이 손상되어 읽을 수 없어요.",
     "library_unavailable":"Flow 보관함을 읽지 못했어요.",
     "flow_changed":"그사이 Flow가 다른 곳에서 바뀌어 저장하지 않았어요. 새로고침한 뒤 다시 고쳐 주세요.",
     "invalid_flow_digest":"Flow의 현재 상태를 확인하지 못해 저장하지 않았어요. 새로고침한 뒤 다시 고쳐 주세요.",
     "flow_too_large":"Flow 파일이 너무 커서 읽지 않았어요(최대 4MB).",
     "file_unavailable":"선택한 파일을 읽지 못했어요. 파일 위치와 권한을 확인하세요.",
     "invalid_arguments":"바꿀 내용이 없거나 형식이 맞지 않아 저장하지 않았어요.",
     "runtime_unavailable":"Haejo 실행 파일을 찾지 못했어요. 앱을 다시 설치해 주세요."][code]
    return known ?? ("오류 코드: " + String(code.prefix(80)) + (detail.isEmpty ? "" : " · " + String(detail.prefix(160))))
}

/// What the page shows after a run that did not finish.
struct FlowFailure: Equatable {
    static let prefix = "다음에 할 일: "
    /// The same sentence as `failure_guidance._RETRY["not_started"]`.
    static let safeWords = "아직 보낸 입력이 없으니, 확인한 뒤 다시 실행해도 돼요."
    static let earlierWords = "이번에는 보낸 입력이 없지만, 앞선 실행에서 입력을 보냈을 수 있어요. 다시 실행하기 전에 앱의 지금 상태를 먼저 확인하세요."
    var name: String
    let target: String
    let appName: String
    let title: String
    let advice: String
    let guided: Bool
    /// The run's own evidence says no input was sent, and no earlier run left
    /// one unchecked. Anything else needs a look at the app first.
    let safeToRepeat: Bool
    let log: String
    var message: String { name + " " + title + (advice.isEmpty ? "" : "\n" + advice) }

    /// `afterUnchecked`: an earlier run of this flow may have sent input, and
    /// this run's own evidence knows nothing about it.
    init(flow: FlowSummary, code: Int32, output: String, afterUnchecked: Bool) {
        name = flow.name; target = flow.target; appName = flow.appName
        let lines = output.split(whereSeparator:\.isNewline).map { $0.trimmingCharacters(in:.whitespaces) }.filter { !$0.isEmpty }
        let guidance = lines.filter { $0.hasPrefix(FlowFailure.prefix) }
        guided = !guidance.isEmpty
        safeToRepeat = !afterUnchecked && guided && guidance.allSatisfy { $0.contains(FlowFailure.safeWords) }
        let said = guidance.last ?? String(lines.suffix(3).joined(separator:"\n").prefix(600))
        advice = afterUnchecked ? said.replacingOccurrences(of:FlowFailure.safeWords, with:FlowFailure.earlierWords) : said
        // The CLI says `unverified` when the change may well have happened.
        title = lines.contains { $0.hasPrefix("unverified — ") } ? "결과를 확인하지 못함" : "실패 (종료 코드 \(code))"
        log = lines.joined(separator:"\n")
    }
}

/// The Flow page inside the Haejo window: list, inspect, run, edit defaults
/// and request sentences, rename, delete. Steps are shown, not edited — a step
/// change is a re-authoring, and the CLI refuses edits that would not parse.
final class FlowLibraryPage: NSObject, NSTableViewDataSource, NSTableViewDelegate, NSSearchFieldDelegate, NSSplitViewDelegate {
    typealias Runner = ([String]) throws -> (Int32, Data)
    let view = NSStackView()
    let table = NSTableView()
    let search = NSSearchField()
    let summary = activityLabel("불러오는 중…", 12, secondary:true)
    let status = activityLabel("", 12, secondary:true)
    let detail = ActivityDocumentStack()
    let split = NSSplitView()
    weak var window: NSWindow?
    private let runner: Runner
    private let queue = DispatchQueue(label:"open330.haejo.flow-library", qos:.userInitiated)
    private(set) var flows: [FlowSummary] = []
    private(set) var filtered: [FlowSummary] = []
    private(set) var current: FlowSummary? { didSet { updateDefaultButton() } }
    private(set) var storePath = ""
    var paramFields: [String: NSTextField] = [:]
    let intentsView = NSTextView()
    private var readinessLabel: NSTextField?
    private var actionButtons: [NSButton] = []
    let failureRow = NSStackView()
    let openApp = NSButton(title:"", target:nil, action:nil)
    private(set) var failure: FlowFailure?
    private var failedApp: URL?
    /// Flows whose last run may have sent input, by name. Only a finished run
    /// clears one: picking another flow, searching or saving does not.
    private(set) var unchecked: [String: FlowFailure] = [:]
    private var detailRequest: (name: String, id: UUID)?
    private var updatingSelection = false
    private var pending = 0
    var busy: Bool { pending > 0 }
    private(set) var running = false

    /// `launcher` is the runtime the app resolved (installed bundle or a
    /// checkout preview); without one, the installed bundle's own copy.
    static func launcherRunner(_ launcher: URL? = nil) -> Runner {
        let launcher = launcher ?? Bundle.main.resourceURL?.appendingPathComponent("runtime/launcher/haejo")
        return { args in
            guard let launcher, FileManager.default.isExecutableFile(atPath:launcher.path) else {
                throw NSError(domain:"HaejoFlows", code:1)
            }
            let process = Process(); process.executableURL = launcher; process.arguments = args
            let output = Pipe(); process.standardOutput = output; process.standardError = output
            process.standardInput = FileHandle.nullDevice
            try process.run()
            let data = output.fileHandleForReading.readDataToEndOfFile(); process.waitUntilExit()
            return (process.terminationStatus, data)
        }
    }

    init(runner: Runner? = nil) {
        self.runner = runner ?? FlowLibraryPage.launcherRunner()
        super.init()
        build()
    }

    private func build() {
        view.orientation = .vertical; view.alignment = .leading; view.spacing = 16
        let heading = activityLabel("저장된 Flow", 24, .semibold)
        let refresh = NSButton(title:"새로고침", image:NSImage(systemSymbolName:"arrow.clockwise", accessibilityDescription:nil) ?? NSImage(), target:self, action:#selector(reload))
        refresh.bezelStyle = .rounded; refresh.imagePosition = .imageLeading
        let top = NSStackView(views:[heading,NSView(),refresh]); top.alignment = .centerY
        search.placeholderString = "이름·앱·요청 문장 검색"; search.delegate = self
        search.setAccessibilityIdentifier("haejo.flows.search")
        let list = NSScrollView(); list.hasVerticalScroller = true; list.autohidesScrollers = true
        table.addTableColumn(NSTableColumn(identifier:NSUserInterfaceItemIdentifier("flow")))
        table.headerView = nil; table.rowHeight = 58; table.intercellSpacing = .zero; table.style = .fullWidth
        table.delegate = self; table.dataSource = self; table.columnAutoresizingStyle = .lastColumnOnlyAutoresizingStyle
        table.setAccessibilityIdentifier("haejo.flows.list"); list.documentView = table
        let details = NSScrollView(); details.hasVerticalScroller = true; details.autohidesScrollers = true
        detail.orientation = .vertical; detail.alignment = .leading; detail.spacing = 10
        detail.edgeInsets = NSEdgeInsets(top:24,left:24,bottom:24,right:24); detail.translatesAutoresizingMaskIntoConstraints = false
        details.documentView = detail
        detail.widthAnchor.constraint(equalTo:details.contentView.widthAnchor).isActive = true
        split.isVertical = true; split.dividerStyle = .thin; split.delegate = self
        split.wantsLayer = true; split.layer?.cornerRadius = 10; split.layer?.masksToBounds = true
        split.addArrangedSubview(list); split.addArrangedSubview(details)
        split.setHoldingPriority(.defaultHigh,forSubviewAt:0); split.setHoldingPriority(.defaultLow,forSubviewAt:1)
        list.widthAnchor.constraint(greaterThanOrEqualToConstant:240).isActive = true
        details.widthAnchor.constraint(greaterThanOrEqualToConstant:300).isActive = true
        status.setAccessibilityIdentifier("haejo.flows.status"); say("")
        openApp.target = self; openApp.action = #selector(openFailedApp); openApp.bezelStyle = .rounded
        openApp.setAccessibilityIdentifier("haejo.flows.open-app")
        failureRow.spacing = 8
        failureRow.addArrangedSubview(openApp)
        failureRow.addArrangedSubview(button("자세한 기록…","doc.text",#selector(showFailureLog),"haejo.flows.failure-log"))
        for v in [top,summary,search,split,status,failureRow] as [NSView] { view.addArrangedSubview(v) }
        view.setCustomSpacing(8, after:status)
        for v in [top,search,split,status] as [NSView] { v.widthAnchor.constraint(equalTo:view.widthAnchor).isActive = true }
        split.heightAnchor.constraint(greaterThanOrEqualToConstant:240).isActive = true
        intentsView.isRichText = false; intentsView.font = .systemFont(ofSize:12)
        intentsView.isAutomaticQuoteSubstitutionEnabled = false; intentsView.isAutomaticTextReplacementEnabled = false
        intentsView.setAccessibilityIdentifier("haejo.flows.intents")
        showDetail(nil)
    }

    // MARK: status

    /// Every line under the list goes through here, so a failure's buttons
    /// never stay next to a later message.
    private func say(_ text: String, failure: FlowFailure? = nil) {
        let app = failure.flatMap { FlowLibraryPage.application($0.target) }
        self.failure = failure; failedApp = app
        status.stringValue = text
        // Guidance is short and must be read whole; raw output is cut.
        status.maximumNumberOfLines = failure?.guided == true ? 0 : 4
        status.textColor = failure == nil ? .secondaryLabelColor : .labelColor
        failureRow.isHidden = failure == nil
        openApp.isHidden = app == nil
        if let failure, let app {
            // The page's own name for the app; a raw bundle id becomes the app's.
            openApp.title = (failure.appName != failure.target ? failure.appName : app.deletingPathExtension().lastPathComponent) + " 열어 확인"
        }
        updateDefaultButton()
    }

    /// Nothing was sent now, but an earlier run may have: its warning and its
    /// buttons stay.
    private func sayNotRun(_ name: String, _ reason: String) {
        let left = unchecked[name]
        say((current?.name == name ? "" : name + ": ") + reason + (left == nil ? "" : "\n" + FlowFailure.earlierWords), failure:left)
    }

    private func updateDefaultButton() {
        // Return never runs a flow: it is also how an editor ends. After a run
        // that may have sent input it opens the app to check, as long as the
        // message is about the flow on screen.
        let check = current.map { failure?.name == $0.name && unchecked[$0.name] != nil } ?? false
        openApp.keyEquivalent = check && failedApp != nil ? "\r" : ""
    }

    /// Flow targets are bundle ids or app names; a parameterized one has no app.
    static func application(_ target: String) -> URL? {
        if let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier:target) { return url }
        return NSWorkspace.shared.runningApplications.first { $0.activationPolicy == .regular && $0.localizedName == target }?.bundleURL
    }

    @objc func openFailedApp() {
        guard let failedApp else { return }
        NSWorkspace.shared.openApplication(at:failedApp, configuration:NSWorkspace.OpenConfiguration())
    }

    /// A refused run has no log of its own: this is the last one that started.
    let failureLogTitle = "마지막으로 실행한 기록"

    @objc func showFailureLog() {
        guard let failure, let window else { return }
        let alert = NSAlert(); alert.messageText = failureLogTitle
        alert.informativeText = "화면에서 읽은 글자가 들어 있을 수 있으니, 복사해 보내기 전에 확인하세요."
        let scroll = NSScrollView(frame:NSRect(x:0,y:0,width:460,height:220)); scroll.hasVerticalScroller = true; scroll.borderType = .bezelBorder
        let text = NSTextView(frame:NSRect(origin:.zero,size:scroll.contentSize)); text.isEditable = false
        text.isVerticallyResizable = true; text.autoresizingMask = [.width]; text.font = .monospacedSystemFont(ofSize:11, weight:.regular)
        text.string = failure.log.isEmpty ? "남은 기록이 없어요." : failure.log
        text.setAccessibilityIdentifier("haejo.flows.failure-log-text"); scroll.documentView = text
        alert.accessoryView = scroll; alert.addButton(withTitle:"닫기"); alert.addButton(withTitle:"복사")
        alert.beginSheetModal(for:window) { response in
            guard response == .alertSecondButtonReturn else { return }
            NSPasteboard.general.clearContents(); NSPasteboard.general.setString(failure.log, forType:.string)
        }
    }

    // MARK: data

    private func call(_ args: [String]) -> (Int32, [String: Any]) {
        do {
            let (code, data) = try runner(["flows"] + args + ["--json"])
            guard data.count <= 8_388_608, let object = try? JSONSerialization.jsonObject(with:data) as? [String: Any] else {
                return (code, ["ok": false, "error": "library_unavailable"])
            }
            return (code, object)
        } catch { return (1, ["ok": false, "error": "runtime_unavailable"]) }
    }

    /// Requests run one at a time, in order, on a serial queue; none is
    /// dropped because another is still running.
    private func perform(_ args: [String], accepting: @escaping () -> Bool = { true },
                         onFailure: ((String) -> Void)? = nil,
                         _ done: @escaping ([String: Any]) -> Void) {
        pending += 1; updateButtons()
        queue.async { [weak self] in
            guard let self else { return }
            let (_, result) = self.call(args)
            DispatchQueue.main.async {
                self.pending -= 1; self.updateButtons()
                guard accepting() else { return }
                if (result["ok"] as? Bool) != true {
                    let message = flowErrorMessage(result["error"] as? String ?? "library_unavailable", result["detail"] as? String ?? "")
                    self.say(message)
                    onFailure?(message)
                    return
                }
                done(result)
            }
        }
    }

    @objc func reload() {
        perform([]) { [weak self] result in self?.apply(list:result) }
    }

    func apply(list result: [String: Any]) {
        storePath = result["store"] as? String ?? ""
        flows = FlowLibraryPage.ordered(result)
        applyFilter(refreshSelection: true)
    }

    /// Readable flows first, by name; damaged files after them.
    static func ordered(_ result: [String: Any]) -> [FlowSummary] {
        (result["flows"] as? [[String: Any]] ?? []).compactMap(FlowSummary.init)
            .sorted { ($0.ok ? 0 : 1, $0.name) < ($1.ok ? 0 : 1, $1.name) }
    }

    func applyFilter(refreshSelection: Bool = false) {
        let selected = current?.name ?? (filtered.indices.contains(table.selectedRow) ? filtered[table.selectedRow].name : nil)
        let query = search.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)
        filtered = flows.filter { f in
            query.isEmpty || ([f.name, f.appName, f.target] + f.intents).joined(separator:" ").localizedCaseInsensitiveContains(query)
        }
        summary.stringValue = flows.isEmpty ? "저장된 Flow가 없어요" : "Flow \(flows.count)개 · \(filtered.count)개 표시" + (storePath.isEmpty ? "" : " · " + (storePath as NSString).abbreviatingWithTildeInPath)
        updatingSelection = true
        table.reloadData()
        let row = filtered.firstIndex { $0.name == selected } ?? 0
        if filtered.indices.contains(row) {
            table.selectRowIndexes(IndexSet(integer: row), byExtendingSelection: false)
        } else {
            table.deselectAll(nil)
        }
        updatingSelection = false
        if filtered.indices.contains(row) {
            let name = filtered[row].name
            // A search that lands on another flow leaves the old flow's
            // message; a reload keeps it ("삭제했어요" is about a gone flow).
            if !refreshSelection, name != selected { say("") }
            if refreshSelection || (current?.name != name && detailRequest?.name != name) {
                load(name)
            }
        } else {
            if failure != nil { say("") }
            clearDetailSelection()
        }
    }

    private func clearDetailSelection() {
        detailRequest = nil
        current = nil
        showDetail(nil)
    }

    func load(_ name: String) {
        let request = UUID()
        detailRequest = (name, request)
        if current?.name != name {
            current = nil
            showDetail(nil, loadingName: name)
        }
        perform(["show", name], accepting: { [weak self] in
            guard let self, self.detailRequest?.id == request else { return false }
            self.detailRequest = nil
            return true
        },
                onFailure: { [weak self] message in self?.showDetailError(message) }) { [weak self] result in
            guard let self else { return }
            guard let object = result["flow"] as? [String: Any], let flow = FlowSummary(object) else {
                self.showDetailError(flowErrorMessage("library_unavailable")); return
            }
            self.apply(detail:flow)
        }
    }

    private func showDetailError(_ message: String) {
        guard current == nil else { return }
        showDetail(nil, message: message)
    }

    func apply(detail flow: FlowSummary) {
        if current == flow { return }
        if current?.matches(flow) == true {
            updateReadiness(flow.readiness)
            return
        }
        // The message stays: a run that ended after another flow was picked
        // is reported here, and names its flow.
        let switched = current?.name != flow.name
        current = flow; showDetail(flow)
        // Under another message ("삭제했어요", a run that ended meanwhile) the
        // warning is added, never dropped: 실행 is one click away.
        if switched, let left = unchecked[flow.name], failure?.name != flow.name {
            let earlier = status.stringValue
            say((earlier.isEmpty ? "" : earlier + "\n") + left.message, failure:left)
            // Two messages do not fit the limit for one.
            if !earlier.isEmpty { status.maximumNumberOfLines = 0 }
        }
    }

    private func updateReadiness(_ readiness: FlowReadiness?) {
        current?.readiness = readiness
        readinessLabel?.stringValue = readiness?.explanation ?? "실행할 때 대상 앱과 화면 상태를 확인합니다."
    }

    func controlTextDidChange(_ obj: Notification) { if (obj.object as? NSSearchField) === search { applyFilter() } }

    // MARK: table

    func numberOfRows(in tableView: NSTableView) -> Int { filtered.count }
    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        guard filtered.indices.contains(row) else { return nil }
        let f = filtered[row]
        let title = activityLabel(f.name, 13, .semibold)
        let subtitle = activityLabel(f.ok ? "\(f.appName) · \(f.stepCount)단계" + (f.source == "user" ? "" : " · 기본 제공") : flowErrorMessage(f.error), 11, secondary:true)
        let mark = activityLabel(!f.ok ? "읽을 수 없음" : f.consequential > 0 ? "확인 \(f.consequential)" : "", 11, .semibold)
        mark.textColor = f.ok ? .systemOrange : .systemRed
        let cell = ActivityRowCell(mark: mark)
        for v in [title,subtitle] { v.maximumNumberOfLines = 1; v.lineBreakMode = .byTruncatingTail }
        for v in [title,subtitle,mark] { cell.addSubview(v); v.translatesAutoresizingMaskIntoConstraints = false }
        cell.textField = title
        NSLayoutConstraint.activate([title.leadingAnchor.constraint(equalTo:cell.leadingAnchor,constant:12),title.topAnchor.constraint(equalTo:cell.topAnchor,constant:11),
            title.trailingAnchor.constraint(lessThanOrEqualTo:mark.leadingAnchor,constant:-8),mark.trailingAnchor.constraint(equalTo:cell.trailingAnchor,constant:-12),
            mark.topAnchor.constraint(equalTo:title.topAnchor),subtitle.leadingAnchor.constraint(equalTo:title.leadingAnchor),
            subtitle.trailingAnchor.constraint(equalTo:cell.trailingAnchor,constant:-12),subtitle.topAnchor.constraint(equalTo:title.bottomAnchor,constant:4)])
        return cell
    }
    func tableViewSelectionDidChange(_ notification: Notification) {
        guard !updatingSelection else { return }
        guard filtered.indices.contains(table.selectedRow) else {
            clearDetailSelection()
            say("")
            return
        }
        let name = filtered[table.selectedRow].name
        if current?.name != name && detailRequest?.name != name {
            say(""); load(name)
        }
    }

    // MARK: detail

    private func button(_ title: String, _ icon: String, _ selector: Selector, _ id: String) -> NSButton {
        let b = NSButton(title:title, image:NSImage(systemSymbolName:icon, accessibilityDescription:nil) ?? NSImage(), target:self, action:selector)
        b.bezelStyle = .rounded; b.imagePosition = .imageLeading; b.setAccessibilityIdentifier(id)
        return b
    }

    private func section(_ title: String) -> NSTextField { activityLabel(title, 13, .semibold) }

    func showDetail(_ flow: FlowSummary?, loadingName: String? = nil, message: String? = nil) {
        for v in detail.arrangedSubviews { detail.removeArrangedSubview(v); v.removeFromSuperview() }
        paramFields = [:]; actionButtons = []; readinessLabel = nil
        defer {
            for view in detail.arrangedSubviews {
                view.widthAnchor.constraint(equalTo: detail.widthAnchor, constant: -48).isActive = true
            }
            layoutDetail()
        }
        guard let f = flow else {
            let emptyTitle: String
            if flows.isEmpty { emptyTitle = "아직 저장된 Flow가 없어요" }
            else if filtered.isEmpty { emptyTitle = "검색 결과가 없어요" }
            else { emptyTitle = "Flow를 선택하세요" }
            let title = message ?? loadingName.map { "\($0) 불러오는 중…" } ?? emptyTitle
            detail.addArrangedSubview(activityLabel(title, 20, .semibold))
            if message == nil && loadingName == nil && flows.isEmpty {
                detail.addArrangedSubview(activityLabel("Flow를 보관함에 저장하면 여기에서 확인하고 다시 실행할 수 있어요.", 13, secondary: true))
            }
            return
        }
        detail.addArrangedSubview(activityLabel(f.name, 20, .semibold))
        guard f.ok else {
            detail.addArrangedSubview(activityLabel(flowErrorMessage(f.error, f.detail), 13))
            detail.addArrangedSubview(activityLabel(f.path, 11, secondary:true))
            let row = NSStackView(views:[button("Finder에서 보기","folder",#selector(reveal),"haejo.flows.reveal")])
            if f.editable { row.addArrangedSubview(button("삭제…","trash",#selector(confirmRemove),"haejo.flows.remove")) }
            actionButtons = row.arrangedSubviews.compactMap { $0 as? NSButton }
            detail.addArrangedSubview(row); return
        }
        var facts = "\(f.appName) · \(f.stepCount)단계"
        if f.decisions > 0 { facts += " · 판단 지점 \(f.decisions)곳(모델 호출)" }
        facts += f.source == "user" ? "" : " · 앱에 포함된 Flow(읽기 전용)"
        detail.addArrangedSubview(activityLabel(facts, 13, .medium))
        let readiness = activityLabel(f.readiness?.explanation ?? "실행할 때 대상 앱과 화면 상태를 확인합니다.", 12, secondary: true)
        readiness.setAccessibilityIdentifier("haejo.flows.readiness")
        readinessLabel = readiness
        detail.addArrangedSubview(readiness)
        let run = button("실행", "play.fill", #selector(runFlow), "haejo.flows.run")
        // Two rows: four buttons in one do not fit the smallest window, and
        // the first to be squeezed out was 실행.
        var rows = [NSStackView(views:[run, button("Finder에서 보기","folder",#selector(reveal),"haejo.flows.reveal")])]
        if f.editable {
            rows.append(NSStackView(views:[button("이름 변경…","pencil",#selector(promptRename),"haejo.flows.rename"),
                                           button("삭제…","trash",#selector(confirmRemove),"haejo.flows.remove")]))
        }
        for row in rows {
            row.spacing = 8; detail.addArrangedSubview(row)
            actionButtons += row.arrangedSubviews.compactMap { $0 as? NSButton }
        }

        detail.addArrangedSubview(divider())
        detail.addArrangedSubview(section("입력값"))
        if f.params.isEmpty {
            detail.addArrangedSubview(activityLabel("입력값 없이 항상 같은 작업을 합니다.", 12, secondary:true))
        } else {
            detail.addArrangedSubview(activityLabel("실행할 때 이 값을 씁니다. 비워 두면 실행마다 직접 넣어야 해요." + (f.editable ? " 기본값으로 남기려면 저장을 누르세요." : ""), 12, secondary:true))
            for (name, value) in f.params {
                let label = activityLabel(name, 12, .medium)
                let field = NSTextField(string:value ?? ""); field.placeholderString = "실행할 때 입력"
                field.setAccessibilityIdentifier("haejo.flows.param." + name)
                field.setAccessibilityLabel(name)
                paramFields[name] = field
                detail.addArrangedSubview(label)
                detail.setCustomSpacing(4, after: label)
                detail.addArrangedSubview(field)
            }
        }
        detail.addArrangedSubview(section("요청 문장"))
        detail.addArrangedSubview(activityLabel("에이전트가 이 Flow를 찾을 때 맞춰 보는 문장이에요. 한 줄에 하나, 입력값은 {{이름}}으로 씁니다.", 12, secondary:true))
        intentsView.string = f.intents.joined(separator:"\n"); intentsView.isEditable = f.editable
        let box = NSScrollView(); box.documentView = intentsView; box.hasVerticalScroller = true; box.borderType = .bezelBorder
        intentsView.minSize = NSSize(width:0,height:64); intentsView.isVerticallyResizable = true
        intentsView.autoresizingMask = [.width]; intentsView.textContainer?.widthTracksTextView = true
        box.heightAnchor.constraint(equalToConstant:72).isActive = true
        detail.addArrangedSubview(box)
        if f.editable {
            let save = button("입력값·문장 저장", "square.and.arrow.down", #selector(saveFields), "haejo.flows.save")
            actionButtons.append(save); detail.addArrangedSubview(NSStackView(views:[save]))
        }

        detail.addArrangedSubview(divider())
        detail.addArrangedSubview(section("단계"))
        for step in f.steps {
            let icon = NSImageView(image:NSImage(systemSymbolName:step.consequential ? "exclamationmark.triangle" : step.action == "decide" ? "sparkles" : "circle", accessibilityDescription:nil) ?? NSImage())
            icon.contentTintColor = step.consequential ? .systemOrange : .tertiaryLabelColor
            icon.widthAnchor.constraint(equalToConstant:16).isActive = true; icon.heightAnchor.constraint(equalToConstant:16).isActive = true
            let title = activityLabel("\(step.index). \(step.actionTitle)" + (step.label.isEmpty ? "" : " · " + step.label), 12, .medium)
            let texts = column([title])
            if step.consequential { texts.addArrangedSubview(activityLabel("실행 전에 확인 · " + step.reason, 11, secondary:true)) }
            let checks = step.verification.compactMap(\.description)
            if !checks.isEmpty {
                texts.addArrangedSubview(activityLabel("실행 중 확인 · " + checks.joined(separator: ", "), 11, secondary: true))
            }
            if step.allowsUnverified {
                texts.addArrangedSubview(activityLabel("이 단계는 결과 확인 없이 진행할 수 있어요.", 11, secondary: true))
            }
            let line = NSStackView(views:[icon, texts]); line.alignment = .top; line.spacing = 10
            texts.widthAnchor.constraint(equalTo: line.widthAnchor, constant: -26).isActive = true
            for text in texts.arrangedSubviews {
                text.widthAnchor.constraint(equalTo: texts.widthAnchor).isActive = true
            }
            detail.addArrangedSubview(line)
        }
        detail.addArrangedSubview(activityLabel(f.path, 11, secondary:true))
        updateButtons()
    }

    private func column(_ views: [NSView]) -> NSStackView {
        let s = NSStackView(views:views); s.orientation = .vertical; s.alignment = .leading; s.spacing = 3; return s
    }
    private func divider() -> NSView { let d = NSBox(); d.boxType = .separator; return d }

    func layoutDetail() {
        for v in detail.arrangedSubviews {
            if let f = v as? NSTextField, !f.isEditable { f.preferredMaxLayoutWidth = max(200,detail.frame.width-48) }
        }
        detail.layoutSubtreeIfNeeded(); detail.setFrameSize(NSSize(width:detail.frame.width,height:detail.fittingSize.height))
    }

    private func updateButtons() {
        for b in actionButtons { b.isEnabled = b.accessibilityIdentifier() == "haejo.flows.reveal" || (!busy && !running) }
    }

    // MARK: actions

    func parameterArguments() -> [String] {
        paramFields.keys.sorted().compactMap { key in
            let value = paramFields[key]!.stringValue
            return value.isEmpty ? nil : key + "=" + value
        }.flatMap { ["-p", $0] }
    }

    func runArguments(confirmed: Bool) -> [String] {
        guard let f = current, !f.contentDigest.isEmpty else { return [] }
        return ["run", f.path, "--flow-sha256", f.contentDigest] + parameterArguments() + ["--helper"] + (confirmed ? ["--yes"] : [])
    }

    @objc func runFlow() {
        guard let f = current, f.ok, !busy, !running,
              filtered.indices.contains(table.selectedRow), filtered[table.selectedRow].name == f.name,
              window?.attachedSheet == nil else { return }
        guard !f.contentDigest.isEmpty else {
            say("검토한 Flow를 확인할 수 없어요. 새로고침한 뒤 실행하세요.")
            return
        }
        let missing = f.params.filter { (paramFields[$0.0]?.stringValue ?? "").isEmpty }.map { $0.0 }
        if !missing.isEmpty { say("입력값을 넣어 주세요: " + missing.joined(separator:", ")); return }
        let lasting = f.steps.filter { $0.consequential }
        guard !lasting.isEmpty, let window else { start(f, args: runArguments(confirmed:false)); return }
        let args = runArguments(confirmed:true)
        let alert = confirmation(for: f.name, steps: lasting)
        alert.beginSheetModal(for:window) { [weak self] response in
            guard response == .alertFirstButtonReturn, let self, self.current?.matches(f) == true else { return }
            self.start(f, args: args)
        }
    }

    private func confirmation(for name: String, steps: [FlowStepSummary]) -> NSAlert {
        let alert = NSAlert()
        alert.messageText = "\(name)을(를) 실행할까요?"
        alert.informativeText = "결과가 남는 단계 \(steps.count)개를 확인하세요."
        let scroll = NSTextView.scrollableTextView()
        scroll.frame = NSRect(x: 0, y: 0, width: 440, height: min(180, CGFloat(steps.count) * 36 + 22))
        scroll.borderType = .bezelBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = false
        let text = scroll.documentView as! NSTextView
        text.isEditable = false
        text.font = .systemFont(ofSize: 13)
        text.textContainerInset = NSSize(width: 8, height: 6)
        text.setAccessibilityLabel("실행 전 확인이 필요한 단계")
        text.string = steps.map { "\($0.index). \($0.actionTitle) \($0.label) — \($0.reason)" }.joined(separator: "\n")
        alert.accessoryView = scroll
        alert.addButton(withTitle: "실행")
        alert.addButton(withTitle: "취소")
        return alert
    }

    private func start(_ flow: FlowSummary, args: [String]) {
        guard !running else { return }
        let name = flow.name
        running = true; updateButtons(); say("\(name) 실행 조건 확인 중…")
        queue.async { [weak self] in
            guard let self else { return }
            let (_, preflight) = self.call(["show", name])
            let refreshed = (preflight["flow"] as? [String: Any]).flatMap(FlowSummary.init)
            let blocker: String?
            if preflight["ok"] as? Bool != true || refreshed?.matches(flow) != true {
                blocker = "Flow를 다시 확인할 수 없어요. 새로고침한 뒤 실행하세요."
            } else if refreshed?.readiness?.status == "blocked" {
                blocker = refreshed?.readiness?.explanation
            } else {
                blocker = nil
            }
            DispatchQueue.main.async {
                if self.current?.matches(flow) == true, let refreshed { self.updateReadiness(refreshed.readiness) }
                if let blocker {
                    self.running = false
                    self.updateButtons()
                    self.sayNotRun(name, blocker)
                } else {
                    self.say("\(name) 실행 중… 메뉴바의 Haejo에서 중단할 수 있어요.")
                }
            }
            guard blocker == nil else { return }
            let outcome = Result { try self.runner(args) }
            DispatchQueue.main.async {
                self.running = false; self.updateButtons()
                switch outcome {
                case .failure:
                    self.sayNotRun(name, flowErrorMessage("runtime_unavailable"))
                case .success(let (code, data)):
                    // The end of the output says how the run finished.
                    let text = String(decoding:data.suffix(65536), as:UTF8.self)
                    if code != 0 {
                        let failure = FlowFailure(flow:flow, code:code, output:text, afterUnchecked:self.unchecked[name] != nil)
                        if !failure.safeToRepeat { self.unchecked[name] = failure }
                        self.say(failure.message, failure:failure)
                        return
                    }
                    self.unchecked[name] = nil
                    let tail = text.split(separator:"\n").map { $0.trimmingCharacters(in:.whitespaces) }.filter { !$0.isEmpty }.suffix(3).joined(separator:"\n")
                    self.say("\(name) 완료" + (tail.isEmpty ? "" : "\n" + String(tail.prefix(600))))
                }
            }
        }
    }

    func saveArguments() -> [String] {
        guard let f = current else { return [] }
        var args = ["set", f.name]
        for (name, _) in f.params { args += ["-p", name + "=" + (paramFields[name]?.stringValue ?? "")] }
        let lines = intentsView.string.split(separator:"\n").map { $0.trimmingCharacters(in:.whitespaces) }.filter { !$0.isEmpty }
        if lines != f.intents { args.append("--clear-intents"); for line in lines { args += ["--intent", line] } }
        return args
    }

    @objc func saveFields() {
        guard let f = current, f.editable else { return }
        perform(saveArguments()) { [weak self] result in
            guard let self, let object = result["flow"] as? [String: Any], let flow = FlowSummary(object) else { return }
            self.say("\(flow.name)의 입력값과 문장을 저장했어요.")
            if self.current?.name == f.name { self.apply(detail:flow) }
            self.reloadListOnly()
        }
    }

    private func reloadListOnly() {
        perform([]) { [weak self] result in
            guard let self else { return }
            self.storePath = result["store"] as? String ?? ""
            self.flows = FlowLibraryPage.ordered(result)
            self.applyFilter(refreshSelection: true)
        }
    }

    @objc func promptRename() {
        guard let f = current, f.editable, let window else { return }
        let alert = NSAlert(); alert.messageText = "Flow 이름 변경"
        alert.informativeText = "글자·숫자·밑줄(_)·하이픈(-)을 쓸 수 있어요. 에이전트는 새 이름으로 다시 실행합니다."
        let field = NSTextField(string:f.name); field.frame = NSRect(x:0,y:0,width:280,height:24)
        alert.accessoryView = field; alert.addButton(withTitle:"변경"); alert.addButton(withTitle:"취소")
        alert.window.initialFirstResponder = field
        alert.beginSheetModal(for:window) { [weak self] response in
            guard response == .alertFirstButtonReturn, let self else { return }
            self.rename(f.name, to:field.stringValue.trimmingCharacters(in:.whitespaces))
        }
    }

    func rename(_ old: String, to new: String) {
        guard !new.isEmpty, new != old else { return }
        perform(["rename", old, new]) { [weak self] result in
            guard let self, let object = result["flow"] as? [String: Any], let flow = FlowSummary(object) else { return }
            if var left = self.unchecked.removeValue(forKey:old) { left.name = flow.name; self.unchecked[flow.name] = left }
            self.say("이름을 \(flow.name)(으)로 바꿨어요.")
            if self.current?.name == old { self.apply(detail:flow) }
            self.reloadListOnly()
        }
    }

    @objc func confirmRemove() {
        guard let f = current, f.editable, let window else { return }
        let alert = NSAlert(); alert.messageText = "\(f.name)을(를) 삭제할까요?"
        alert.informativeText = "보관함에서 Flow 파일을 지웁니다. 실행 기록은 남아요."
        alert.addButton(withTitle:"삭제"); alert.addButton(withTitle:"취소"); alert.buttons.first?.hasDestructiveAction = true
        alert.beginSheetModal(for:window) { [weak self] response in
            guard response == .alertFirstButtonReturn, let self else { return }
            self.remove(f.name)
        }
    }

    func remove(_ name: String) {
        perform(["rm", name]) { [weak self] _ in
            guard let self else { return }
            self.unchecked[name] = nil
            self.say("\(name)을(를) 삭제했어요.")
            if self.current?.name == name {
                self.current = nil
                self.showDetail(nil)
            }
            self.reloadListOnly()
        }
    }

    @objc func reveal() {
        guard let f = current, !f.path.isEmpty else { return }
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath:f.path)])
    }

    func splitView(_ splitView: NSSplitView, shouldAdjustSizeOfSubview view: NSView) -> Bool { view === splitView.subviews.last }
    func splitView(_ splitView: NSSplitView, constrainMinCoordinate proposedMinimumPosition: CGFloat, ofSubviewAt dividerIndex: Int) -> CGFloat { 240 }
    func splitView(_ splitView: NSSplitView, constrainMaxCoordinate proposedMaximumPosition: CGFloat, ofSubviewAt dividerIndex: Int) -> CGFloat { min(380,splitView.bounds.width-300) }
}


/// The reference document is read and written by the runtime, just like Flows.
final class MemoryPage: NSObject, NSTextViewDelegate {
    let view = NSStackView()
    let editor = NSTextView()
    let status = activityLabel("", 12, secondary:true)
    private let save = NSButton(title:"저장", target:nil, action:nil)
    private let clear = NSButton(title:"전체 삭제", target:nil, action:nil)
    private let refresh = NSButton(title:"새로고침", target:nil, action:nil)
    weak var window: NSWindow?
    private let runner: FlowLibraryPage.Runner
    private let queue = DispatchQueue(label:"open330.haejo.memory", qos:.userInitiated)
    private var revision: String?
    private var original = ""
    private(set) var busy = false
    var dirty: Bool { editor.string != original }

    init(runner: FlowLibraryPage.Runner? = nil) {
        self.runner = runner ?? FlowLibraryPage.launcherRunner()
        super.init()
        view.orientation = .vertical; view.alignment = .leading; view.spacing = 16
        let title = activityLabel("메모리",24,.semibold)
        let tools = NSStackView(views:[title,NSView(),refresh,clear,save]); tools.spacing = 10
        let explanation = activityLabel("Haejo 작업에서 함께 참고할 선호·규칙·앱 사용 팁을 적어 주세요. 스킬이 작업 시작 전에 읽습니다. 비밀번호나 일회성 작업 내용은 저장하지 마세요.",13,secondary:true)
        let scroll = NSScrollView(); scroll.hasVerticalScroller = true; scroll.borderType = .bezelBorder
        editor.isRichText = false; editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.font = .systemFont(ofSize:14); editor.textContainerInset = NSSize(width:12,height:12)
        editor.minSize = NSSize(width:0,height:280); editor.maxSize = NSSize(width:CGFloat.greatestFiniteMagnitude,height:CGFloat.greatestFiniteMagnitude)
        editor.isVerticallyResizable = true; editor.autoresizingMask = [.width]
        editor.textContainer?.widthTracksTextView = true; editor.delegate = self
        editor.setAccessibilityIdentifier("haejo.memory.text")
        scroll.documentView = editor
        for v in [tools,explanation,scroll,status] { view.addArrangedSubview(v); v.widthAnchor.constraint(equalTo:view.widthAnchor).isActive = true }
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant:280).isActive = true
        for (b, action, id) in [(save,#selector(saveMemory),"save"),(clear,#selector(clearMemory),"clear"),(refresh,#selector(reload),"refresh")] {
            b.target = self; b.action = action; b.bezelStyle = .rounded; b.setAccessibilityIdentifier("haejo.memory."+id)
        }
        updateControls()
    }
    private func updateControls() {
        save.isEnabled = !busy && revision != nil && dirty
        clear.isEnabled = !busy && revision != nil && !editor.string.isEmpty
        refresh.isEnabled = !busy; editor.isEditable = !busy && revision != nil
    }
    func textDidChange(_ notification: Notification) { updateControls() }
    func refreshIfClean() {
        guard !busy, !dirty else { return }
        readMemory()
    }
    private func discardConfirmed(_ message: String) -> Bool {
        let alert = NSAlert(); alert.messageText = message
        alert.addButton(withTitle:"계속"); alert.addButton(withTitle:"취소")
        return alert.runModal() == .alertFirstButtonReturn
    }
    @objc func reload() {
        guard !busy else { return }
        if dirty && !discardConfirmed("저장하지 않은 변경을 버리고 다시 불러올까요?") { return }
        readMemory()
    }
    private func readMemory() { request(["memory","read","--json"], success:"메모리를 불러왔어요.") }
    @objc func saveMemory() {
        guard let revision, !busy else { return }
        let text = editor.string
        request(["memory","set","--revision",revision,"--json"], text:text, success:"메모리를 저장했어요. 다음 작업부터 참조합니다.")
    }
    @objc func clearMemory() {
        guard let revision, !busy, discardConfirmed("저장된 메모리와 편집 중인 내용을 모두 삭제할까요?") else { return }
        request(["memory","clear","--revision",revision,"--json"], success:"메모리를 삭제했어요.")
    }
    private func request(_ args: [String], text: String? = nil, success: String) {
        busy = true; updateControls(); status.stringValue = "처리 중…"
        queue.async { [weak self] in
            guard let self else { return }
            let result = Result { () throws -> [String:Any] in
                var arguments = args
                var folder: URL?
                defer { if let folder { try? FileManager.default.removeItem(at:folder) } }
                if let text {
                    let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
                    try FileManager.default.createDirectory(at:dir,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700])
                    folder = dir
                    let file = dir.appendingPathComponent("memory.txt")
                    try Data(text.utf8).write(to:file,options:.atomic)
                    try FileManager.default.setAttributes([.posixPermissions:0o600],ofItemAtPath:file.path)
                    arguments += ["--file",file.path]
                }
                let (code,data) = try self.runner(arguments)
                let object = (try? JSONSerialization.jsonObject(with:data)) as? [String:Any]
                guard code == 0, let object, object["text"] is String, object["revision"] is String else {
                    throw NSError(domain:"HaejoMemory",code:1,userInfo:[NSLocalizedDescriptionKey:object?["detail"] as? String ?? "메모리를 처리하지 못했어요. 연결 상태를 확인한 뒤 다시 시도해 주세요."])
                }
                return object
            }
            DispatchQueue.main.async {
                self.busy = false
                switch result {
                case .success(let object):
                    self.original = object["text"] as! String; self.editor.string = self.original
                    self.revision = object["revision"] as? String; self.status.stringValue = success
                case .failure(let error): self.status.stringValue = error.localizedDescription
                }
                self.updateControls()
            }
        }
    }
}
