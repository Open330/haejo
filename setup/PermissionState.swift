import Foundation
import CoreGraphics

enum AgentConnection { case missing, current, other, conflict }

enum DesktopSession {
    case available, locked, unavailable

    init(_ session: [String: Any]?) {
        let onConsole = session?["kCGSSessionOnConsoleKey"] ?? session?["OnConsole"]
        let loggedIn = session?["kCGSessionLoginDoneKey"]
        let lock = session?["CGSSessionScreenIsLocked"]
        if Self.flag(lock) == true { self = .locked }
        else if Self.flag(onConsole) == true && Self.flag(loggedIn) == true &&
                (lock == nil || Self.flag(lock) == false) { self = .available }
        else { self = .unavailable }
    }

    private static func flag(_ value: Any?) -> Bool? {
        guard let number = value as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return nil }
        return number.boolValue
    }

    static func current() -> Self { Self(CGSessionCopyCurrentDictionary() as? [String: Any]) }

    var blocker: String? {
        switch self {
        case .available: return nil
        case .locked: return "화면이 잠겨 있어요. 이 Mac에서 잠금을 해제하면 실행할 수 있어요."
        case .unavailable: return "화면 세션을 확인할 수 없어요. 이 Mac의 화면에 로그인한 뒤 다시 확인하세요."
        }
    }
}

struct FirstRunAgent {
    let name: String
    let executable: URL
}

/// Discover installed CLIs without running a shell, provider or login check.
/// GUI apps have a short PATH, so include the usual per-user install locations.
func firstRunAgents(home: URL, environment: [String: String],
                    executable: (String) -> Bool = {
                        FileManager.default.isExecutableFile(atPath: $0)
                            && ((try? URL(fileURLWithPath: $0).resolvingSymlinksInPath().resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true)
                    },
                    listDirectory: (String) -> [String] = {
                        (try? FileManager.default.contentsOfDirectory(atPath: $0)) ?? []
                    }) -> [FirstRunAgent] {
    let paths = (environment["PATH"] ?? "").split(separator: ":").map(String.init)
        + [home.appendingPathComponent(".local/bin").path,
           home.appendingPathComponent(".npm-global/bin").path,
           home.appendingPathComponent(".volta/bin").path,
           "/opt/homebrew/bin", "/usr/local/bin"]
        + nodeManagerBins(home: home, environment: environment, listDirectory: listDirectory)
        // Last: a copy left here by an earlier install must not win over the one in use.
        + [".claude/local", ".bun/bin", "Library/pnpm"].map { home.appendingPathComponent($0).path }
    return [("Claude Code", "claude"), ("Codex", "codex")].compactMap { name, command in
        guard let folder = paths.first(where: { $0.hasPrefix("/") && executable(URL(fileURLWithPath: $0).appendingPathComponent(command).path) }) else { return nil }
        return FirstRunAgent(name: name, executable: URL(fileURLWithPath: folder).appendingPathComponent(command))
    }
}

/// Node version managers keep each version's CLIs in its own bin directory,
/// which a GUI app's PATH never contains. One directory level is listed per
/// manager (no recursion, no shell), newest version first.
func nodeManagerBins(home: URL, environment: [String: String],
                     listDirectory: (String) -> [String]) -> [String] {
    func version(_ name: String) -> [Int] {
        name.drop(while: { $0 == "v" }).split(separator: ".").map { Int($0) ?? -1 }
    }
    func newestFirst(_ root: String, _ suffix: String) -> [String] {
        listDirectory(root).filter { !$0.hasPrefix(".") }
            .sorted { version($1).lexicographicallyPrecedes(version($0)) }
            .map { "\(root)/\($0)/\(suffix)" }
    }
    let nvm = environment["NVM_DIR"].flatMap { $0.hasPrefix("/") ? $0 : nil }
        ?? home.appendingPathComponent(".nvm").path
    var fnmRoots = [home.appendingPathComponent("Library/Application Support/fnm").path,
                    home.appendingPathComponent(".local/share/fnm").path,
                    home.appendingPathComponent(".fnm").path]
    if let custom = environment["FNM_DIR"], custom.hasPrefix("/") { fnmRoots.insert(custom, at: 0) }
    return newestFirst(nvm + "/versions/node", "bin")
        + fnmRoots.flatMap { newestFirst($0 + "/node-versions", "installation/bin") }
}

/// What the first-run button may do after a Terminal session was opened.
/// The launcher deleting itself only says the session started; nothing here
/// observes, or claims, that the agent finished the task.
enum FirstRunStart: Equatable {
    case idle             // nothing pending; the button may start a session
    case opening          // Terminal has the launcher; it has not run yet
    case handedOff        // the launcher ran and removed itself
}

let firstRunHold: TimeInterval = 20

func firstRunStartState(startedAt: Date?, launcherExists: Bool, now: Date,
                        hold: TimeInterval = firstRunHold) -> FirstRunStart {
    guard let startedAt, now.timeIntervalSince(startedAt) < hold, now >= startedAt else { return .idle }
    return launcherExists ? .opening : .handedOff
}

func firstRunShellQuote(_ value: String) -> String {
    "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
}

/// Start a fresh, normal interactive CLI: no resume, permission bypass,
/// model overrides or noninteractive tool approval flags.
/// The agent's own bin directory goes first on PATH: an npm-installed CLI
/// starts with `#!/usr/bin/env node`, and that node lives beside it.
func firstRunCommand(agent: FirstRunAgent, prompt: String, directory: URL) -> String {
    let bin = agent.executable.deletingLastPathComponent().path
    return "#!/bin/zsh\ncd -- \(firstRunShellQuote(directory.path)) || exit 1\nrm -- \"$0\"\n"
        + "export PATH=\(firstRunShellQuote(bin))\"${PATH:+:$PATH}\"\n"
        + "exec \(firstRunShellQuote(agent.executable.path)) \(firstRunShellQuote(prompt))\n"
}

/// The skills folders the installer links into, as it names them.
func agentSkillFolders(home: URL, environment: [String: String]) -> [URL] {
    var folders = [home.appendingPathComponent(".claude/skills"), home.appendingPathComponent(".codex/skills")]
    // The shared skills folder other agents read, when this Mac has one.
    let shared = home.appendingPathComponent(".agents/skills")
    var isFolder: ObjCBool = false
    if FileManager.default.fileExists(atPath: shared.path, isDirectory: &isFolder), isFolder.boolValue { folders.append(shared) }
    for key in ["CLAUDE_CONFIG_DIR", "CODEX_HOME"] {
        if let value = environment[key], !value.isEmpty {
            folders.append(URL(fileURLWithPath: value).appendingPathComponent("skills"))
        }
    }
    return folders
}

/// Inspect the command/skill links the installer owns; never run or change them.
func agentConnectionLinks(root: URL, home: URL, environment: [String: String]) -> [(URL, URL)] {
    func value(_ key: String) -> String? { environment[key].flatMap { $0.isEmpty ? nil : $0 } }
    let bin = value("HAEJO_BIN_DIR") ?? home.appendingPathComponent(".local/bin").path
    let folders = agentSkillFolders(home: home, environment: environment)
    var links = [(URL(fileURLWithPath: bin).appendingPathComponent("haejo"), root.appendingPathComponent("launcher/haejo"))]
    // URL equality includes the directory/trailing-slash flag. Installation
    // identity is the canonical filesystem path, including repeated profiles.
    links += Set(folders.map { $0.resolvingSymlinksInPath().path }).sorted().map {
        (URL(fileURLWithPath: $0, isDirectory: true).appendingPathComponent("haejo"), root.appendingPathComponent("skill"))
    }
    // The same skill under its Korean name (`/해줘`).
    links += Set(folders.map { $0.resolvingSymlinksInPath().path }).sorted().map {
        (URL(fileURLWithPath: $0, isDirectory: true).appendingPathComponent("해줘"), root.appendingPathComponent("skill/ko"))
    }
    return links
}

func agentConnectionReport(root: URL, home: URL, environment: [String: String]) -> [(URL, AgentConnection)] {
    let fm = FileManager.default
    let links = agentConnectionLinks(root: root, home: home, environment: environment)
    var report: [(URL, AgentConnection)] = []
    func ownedSkill(_ folder: URL) -> Bool {
        guard let file = try? FileHandle(forReadingFrom: folder.appendingPathComponent("SKILL.md")) else { return false }
        defer { try? file.close() }
        guard let data = try? file.read(upToCount: 4096), let text = String(data: data, encoding: .utf8) else { return false }
        return text.split(separator: "\n").contains { $0 == "name: haejo" }
    }
    for (link, expected) in links {
        let destination = try? fm.destinationOfSymbolicLink(atPath: link.path)
        if destination == nil && !fm.fileExists(atPath: link.path) { report.append((link, .missing)); continue }
        let resolved = link.resolvingSymlinksInPath()
        if destination != nil && fm.fileExists(atPath: resolved.path) && resolved.path == expected.resolvingSymlinksInPath().path { report.append((link, .current)); continue }
        // A 해줘 folder that is not this installation's is someone else's skill, or the
        // alias of the installation the haejo link already reports.
        if expected.lastPathComponent == "ko" { continue }
        var previous = resolved
        if expected.lastPathComponent == "haejo" {
            guard let destination else { report.append((link, .conflict)); continue }
            let written = URL(fileURLWithPath: destination, relativeTo: link.deletingLastPathComponent()).standardizedFileURL
            if written.path.hasSuffix("/launcher/haejo") {
                previous = written.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("skill")
            } else if written.path.hasSuffix("/.venv/bin/haejo") {
                previous = written.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("skill")
            } else { report.append((link, .conflict)); continue }
        }
        report.append((link, ownedSkill(previous) ? .other : .conflict))
    }
    return report
}

func agentConnection(root: URL, home: URL, environment: [String: String]) -> AgentConnection {
    let states = agentConnectionReport(root: root, home: home, environment: environment).map { $0.1 }
    if states.contains(.conflict) { return .conflict }
    if states.contains(.other) { return .other }
    return states.contains(.missing) ? .missing : .current
}

/// The place that keeps the installer from adding its links, and what the
/// person can do about it. Paths are walked as the installer names them, since
/// `mkdir` stops at a link whose target is gone. Ask only after the installer
/// failed. Reads only.
enum ConnectionBlocker: Equatable {
    case readOnly(String)      // a folder this account cannot write to
    case notAFolder(String)    // a file, or a link that leads to no folder

    func text(home: URL) -> String {
        func shown(_ path: String) -> String {
            path.hasPrefix(home.path + "/") ? "~" + path.dropFirst(home.path.count) : path
        }
        switch self {
        case .readOnly(let path):
            return "‘\(shown(path))’ 폴더에 쓸 수 없어 연결하지 못했어요. 이 폴더의 쓰기 권한을 내 계정에 허용한 뒤 다시 연결해 주세요."
        case .notAFolder(let path):
            return "‘\(shown(path))’ 위치에 폴더가 아닌 파일이나 끊어진 링크가 있어 연결하지 못했어요. 다른 곳으로 옮긴 뒤 다시 연결해 주세요."
        }
    }
}

func agentConnectionBlocker(home: URL, environment: [String: String]) -> ConnectionBlocker? {
    let fm = FileManager.default
    let bin = environment["HAEJO_BIN_DIR"].flatMap { $0.isEmpty ? nil : $0 } ?? home.appendingPathComponent(".local/bin").path
    // In the installer's order. It writes every link again, so a folder whose
    // links are already right still stops it.
    for folder in [URL(fileURLWithPath: bin)] + agentSkillFolders(home: home, environment: environment) {
        var path = folder.path
        // attributesOfItem does not follow a link, so a broken one still counts.
        while path != "/" && (try? fm.attributesOfItem(atPath: path)) == nil {
            path = (path as NSString).deletingLastPathComponent
        }
        var isFolder: ObjCBool = false
        if !fm.fileExists(atPath: path, isDirectory: &isFolder) || !isFolder.boolValue { return .notAFolder(path) }
        if !fm.isWritableFile(atPath: path) { return .readOnly(path) }
    }
    return nil
}

struct PermissionReceipt: Decodable {
    let accessibility_trusted: Bool
    let screen_capture_preflight: Bool
    let bundle_id: String
    let pid: Int
    /// Absent when macOS has no per-app answer.
    let first_task_app_allowed: Bool?
    func valid(for expected: String) -> Bool { bundle_id == expected && pid > 0 }
}

/// macOS 27.3 replaced the Accessibility list and its switches with a pane
/// that takes no dropped app: `+` adds one, and the person then picks which
/// apps it may control. The older pane is a list that accepts a drop. The
/// screen-capture list of 27.3 keeps its switches but takes no drop either.
func controlIsPerApp(_ version: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> Bool {
    (version.majorVersion, version.minorVersion) >= (27, 3)
}

/// The two grants the helper holds, in the order the person is asked for them.
enum Permission: CaseIterable {
    case control, screen

    var title: String {
        switch self {
        case .control: return "앱 조작"
        case .screen: return "화면 캡처 (선택)"
        }
    }
    /// Why, in the person's terms. Accurate to what the helper uses each grant for.
    var reason: String {
        switch self {
        case .control: return "에이전트가 부탁받은 작업에서 버튼을 누르고 글자를 입력하려면 필요해요."
        case .screen: return "접근성 정보만으로 알 수 없는 화면을 확인할 때 앱 창을 캡처하는 데 필요해요."
        }
    }
    /// Where it is in System Settings. macOS 27 renamed the Accessibility pane,
    /// and 27.3 renamed it again.
    func location(perApp: Bool = controlIsPerApp()) -> String {
        switch self {
        case .control: return perApp
            ? "개인정보 보호 및 보안 › 시스템 및 앱 보호 기능 오버라이드 (System & App Protection Override)"
            : "개인정보 보호 및 보안 › 손쉬운 사용 (macOS 27: Device Control and Data Access)"
        case .screen: return "개인정보 보호 및 보안 › 화면 및 시스템 오디오 녹음 (Screen & System Audio Recording)"
        }
    }
    var settingsURL: URL {
        switch self {
        case .control: return URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")!
        case .screen: return URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")!
        }
    }
}

struct SetupState {
    var accessibility = false
    var screen = false
    /// On 27.3 the helper can hold the grant for other apps only.
    var firstTaskAppRefused = false
    /// macOS answers the same for an app set to Ask First and one not added,
    /// so the text covers both.
    var firstTaskHint: String {
        firstTaskAppRefused
            ? "‘TextEdit 허용’을 눌러 Haejo Helper 옆 ⓘ에서 +로 텍스트 편집기(TextEdit)를 추가하세요. 이미 ‘먼저 물어보기’로 등록했다면 ‘먼저 물어보기로 시작’을 누르고 macOS 창에서 허용하세요."
            : "TextEdit에서 예제 문서를 만들고 입력 결과를 확인해요."
    }
    var ready: Bool { accessibility }
    var captureReady: Bool { accessibility && screen }
    func granted(_ permission: Permission) -> Bool {
        permission == .control ? accessibility : screen
    }
    /// The next grant to ask for, in order; nil once both are on.
    var nextNeeded: Permission? { Permission.allCases.first { !granted($0) } }
    /// A failed refresh invalidates old grants: never offer connection from a
    /// stale successful receipt after helper launch, timeout or decoding failure.
    mutating func refresh(_ data: Data?, expected: String) -> Bool {
        guard let data else { self = SetupState(); return false }
        return receive(data, expected: expected)
    }
    mutating func receive(_ data: Data, expected: String) -> Bool {
        guard let receipt = try? JSONDecoder().decode(PermissionReceipt.self, from: data),
              receipt.valid(for: expected) else {
            self = SetupState(); return false
        }
        firstTaskAppRefused = receipt.accessibility_trusted && receipt.first_task_app_allowed == false
        accessibility = receipt.accessibility_trusted
        screen = receipt.screen_capture_preflight
        return true
    }
}

/// A bounded, read-only wait for one grant the person chose to turn on.
///
/// It exists so nobody has to press "check again": after they click "켜기",
/// the helper's own receipt is re-read until the grant appears. It never
/// requests a permission, and it ends on its own — a forgotten setup window
/// does not keep relaunching the helper.
struct PermissionWatch {
    let permission: Permission
    let started: Date
    /// When the person was last seen working in System Settings.
    private(set) var lastUsed: Date
    /// How long the wait lasts once they are somewhere else.
    static let limit: TimeInterval = 180
    /// Reading the steps, choosing apps and two password prompts can outlast
    /// `limit`; Settings left in front does not keep the wait forever.
    static let longest: TimeInterval = 900
    static let interval: TimeInterval = 1.5
    init(permission: Permission, started: Date) {
        self.permission = permission; self.started = started; lastUsed = started
    }
    mutating func used(at now: Date) { lastUsed = now }
    func shouldContinue(at now: Date, state: SetupState) -> Bool {
        !state.granted(permission) && now.timeIntervalSince(lastUsed) < Self.limit
            && now.timeIntervalSince(started) < Self.longest
    }
    /// The per-app pane grants with the first app added, while its sheet still
    /// asks for more apps and "Always". Wait for that sheet to close, however
    /// long it takes: coming back would cover it, or its password prompt.
    /// Holding starts no helper.
    func shouldHold(perApp: Bool, dialogOpen: Bool) -> Bool {
        permission == .control && perApp && dialogOpen
    }
}

/// What a launch puts on screen. A background launch stays in the menu bar;
/// a launch that resumes permission setup returns to the setup window.
enum LaunchSurface { case none, setup, workspace }

func launchSurface(background: Bool, resuming: Bool, connected: Bool) -> LaunchSurface {
    if background { return .none }
    return connected && !resuming ? .workspace : .setup
}

/// Brings setup back after macOS quits Haejo for a Screen Recording change
/// ("Quit & Reopen"). While the person is switching screen capture on, a
/// marker file holds this process's ID and one small shell waits for the
/// process to end; it then opens the app again through LaunchServices, and
/// the new launch shows setup. Quitting from Haejo's own menu, closing setup
/// or the end of the wait removes the marker, and the shell ends with it.
struct SetupResume {
    let marker: URL
    /// A marker older than this is left over from an earlier session.
    /// Dated when a wait starts, so it has to outlast the longest one.
    static let life: TimeInterval = PermissionWatch.longest + 120
    /// $1 process ID, $2 marker, $3 app, $4 opener. Opening an app that macOS
    /// already reopened only asks the running one to show itself.
    static let relauncher = """
    ( trap '' HUP
      while kill -0 "$1" 2>/dev/null; do [ -f "$2" ] || exit 0; sleep 0.5; done
      sleep 1
      [ "$(cat "$2" 2>/dev/null)" = "$1" ] || exit 0
      exec "$4" "$3" ) >/dev/null 2>&1 &
    """
    var owner: String? { try? String(contentsOf: marker, encoding: .utf8) }

    /// True when a relauncher was started; an armed process keeps its one.
    @discardableResult
    func arm(pid: Int32, app: URL, opener: String = "/usr/bin/open") -> Bool {
        if owner == String(pid) {   // a new wait: its shell still runs, its time starts over
            try? FileManager.default.setAttributes([.modificationDate: Date()], ofItemAtPath: marker.path)
            return false
        }
        try? FileManager.default.createDirectory(at: marker.deletingLastPathComponent(), withIntermediateDirectories: true)
        guard (try? Data(String(pid).utf8).write(to: marker, options: .atomic)) != nil else { return false }
        let shell = Process(); shell.executableURL = URL(fileURLWithPath: "/bin/sh")
        shell.arguments = ["-c", Self.relauncher, "haejo-resume", String(pid), marker.path, app.path, opener]
        shell.standardInput = FileHandle.nullDevice
        shell.standardOutput = FileHandle.nullDevice; shell.standardError = FileHandle.nullDevice
        guard (try? shell.run()) != nil else { disarm(pid: pid); return false }
        return true
    }
    func disarm(pid: Int32) {
        if owner == String(pid) { try? FileManager.default.removeItem(at: marker) }
    }
    /// A new launch takes over a recent marker left by the process macOS quit.
    func consume(pid: Int32, now: Date = Date()) -> Bool {
        guard let owner, owner != String(pid) else { return false }
        let written = (try? marker.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
        try? FileManager.default.removeItem(at: marker)
        return written.map { now.timeIntervalSince($0) < Self.life && now >= $0.addingTimeInterval(-5) } ?? false
    }
}

/// System Settings' sidebar (measured on macOS 27.3).
let settingsSidebarWidth: CGFloat = 230

/// Where the helper panel goes next to System Settings (Cocoa coordinates).
/// Beside it on the right if it fits, else on the left, else at the screen
/// edge that covers less of its list — always fully on the screen that holds it.
func accessoryOrigin(settings: CGRect, panel: CGSize, screen: CGRect, gap: CGFloat = 12) -> CGPoint {
    let top = min(settings.maxY, screen.maxY) - panel.height
    var x: CGFloat
    if settings.maxX + gap + panel.width <= screen.maxX {
        x = settings.maxX + gap
    } else if settings.minX - gap - panel.width >= screen.minX {
        x = settings.minX - gap - panel.width
    } else {
        // No room beside Settings: cover its sidebar, which this step never
        // needs. The app list and the + under its left end must stay in reach.
        let content = settings.minX + settingsSidebarWidth
        let left = max(screen.minX, settings.minX - gap - panel.width)
        let right = min(screen.maxX, settings.maxX + gap + panel.width) - panel.width
        x = max(0, left + panel.width - content) <= max(0, settings.maxX - right) ? left : right
    }
    x = max(screen.minX, min(x, screen.maxX - panel.width))
    let y = max(screen.minY, min(top, screen.maxY - panel.height))
    return CGPoint(x: x, y: y)
}

/// The same place, unless a dialog of System Settings (a wide file panel, for
/// one) lies there: then the nearest side or corner that stays clear of it. The
/// person works in that dialog, so the window behind it may be covered.
/// Without a clear spot the usual place is returned and the guide hides.
func accessoryOrigin(settings: CGRect, panel: CGSize, screen: CGRect, dialogs: [CGRect]) -> CGPoint {
    let usual = accessoryOrigin(settings: settings, panel: panel, screen: screen)
    func clear(_ origin: CGPoint) -> Bool { !guideCovers(CGRect(origin: origin, size: panel), dialogs: dialogs) }
    if clear(usual) { return usual }
    // A panel larger than the screen has nowhere else to go.
    guard panel.width <= screen.width, panel.height <= screen.height else { return usual }
    let xs = [usual.x, screen.minX, screen.maxX - panel.width]
    let ys = [usual.y, screen.minY, screen.maxY - panel.height]
    let spots = xs.flatMap { x in ys.map { CGPoint(x: x, y: $0) } }.filter(clear)
    return spots.min { hypot($0.x - usual.x, $0.y - usual.y) < hypot($1.x - usual.x, $1.y - usual.y) } ?? usual
}

/// A CGWindowList rectangle (top-left origin of the primary display) in Cocoa
/// coordinates (bottom-left origin).
func cocoaRect(fromWindowList rect: CGRect, primaryHeight: CGFloat) -> CGRect {
    CGRect(x: rect.minX, y: primaryHeight - rect.maxY, width: rect.width, height: rect.height)
}


// The release layout has one fixed payload location; caller text cannot pick
// another interpreter. Absolute roots retain the checkout preview contract.
func setupRuntimeRoot(_ config: [String:String], resources: URL) -> URL? {
    if Set(config.keys) == Set(["root"]), let path = config["root"], path.hasPrefix("/") {
        return URL(fileURLWithPath:path)
    }
    guard config == ["bundledRoot":"runtime"] else { return nil }
    let base=resources.resolvingSymlinksInPath()
    let root=base.appendingPathComponent("runtime").resolvingSymlinksInPath()
    var directory: ObjCBool = false
    guard root.path.hasPrefix(base.path + "/"),
          FileManager.default.fileExists(atPath: root.path, isDirectory: &directory), directory.boolValue else { return nil }
    return root
}

/// macOS attributes the embedded helper's screen capture to its enclosing app.
/// Accessibility stays with the helper. A checkout preview has no enclosing
/// runtime app, so both permissions continue to belong to the external helper.
func permissionApp(_ permission: Permission, helper: URL, setupApp: URL, bundledRuntime: Bool) -> URL {
    permission == .screen && bundledRuntime ? setupApp : helper
}

/// Show the actual installed bundle's name, including a genuine legacy build.
func permissionAppName(_ app: URL) -> String {
    if FileManager.default.fileExists(atPath: app.path) {
        let shown = FileManager.default.displayName(atPath: app.path)
        return shown.hasSuffix(".app") ? String(shown.dropLast(4)) : shown
    }
    let bundle = Bundle(url: app)
    for key in ["CFBundleDisplayName", "CFBundleName"] {
        if let name = bundle?.object(forInfoDictionaryKey: key) as? String, !name.isEmpty {
            return name
        }
    }
    return app.deletingPathExtension().lastPathComponent
}

/// Select the full Settings window, not a small authentication dialog. Once
/// chosen, keep its window number while a modal window moves to the front.
struct SettingsWindowCandidate {
    let id: UInt32
    let bounds: CGRect
    var layer = 0
}

/// Ordinary windows, and the modal level where macOS 27.3 puts the app file
/// panel. Menus sit higher: the guide stays while the + menu is open.
let settingsWindowLayers: Set<Int> = [0, Int(CGWindowLevelForKey(.modalPanelWindow))]

/// The password dialog, sheets and file panels System Settings has open over
/// its main window (on macOS 27.2 the password dialog is a 260x348 window).
func settingsDialogs(_ candidates: [SettingsWindowCandidate], main: UInt32) -> [CGRect] {
    candidates.filter { $0.id != main }.map(\.bounds)
}

/// The guide floats above every window, so it steps aside for a dialog it
/// would cover. Beside one, it stays: the next steps happen in that dialog.
func guideCovers(_ guide: CGRect, dialogs: [CGRect]) -> Bool {
    dialogs.contains { $0.intersects(guide) }
}

func settingsMainWindow(_ candidates: [SettingsWindowCandidate], anchoredID: UInt32?) -> SettingsWindowCandidate? {
    let windows = candidates.filter { $0.layer == 0 && $0.bounds.width >= 500 && $0.bounds.height >= 400 }
    if let anchoredID {
        if let pinned = windows.first(where: { $0.id == anchoredID }) { return pinned }
        // Reopened Settings gets a new number. Wait out any small modal first.
        if candidates.contains(where: { $0.bounds.width < 500 || $0.bounds.height < 400 }) { return nil }
    }
    return windows.max { $0.bounds.width * $0.bounds.height < $1.bounds.width * $1.bounds.height }
}
