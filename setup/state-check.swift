import Foundation
@main struct Checks {
 static func main() {
  var state = SetupState()
  func json(_ text:String)->Data { text.data(using:.utf8)! }
  assert(state.receive(json("{\"accessibility_trusted\":true,\"screen_capture_preflight\":false,\"bundle_id\":\"open330.haejo.helper\",\"pid\":123}"),expected:"open330.haejo.helper"))
  assert(state.accessibility && !state.screen && state.ready && !state.captureReady)
  for text in ["{}", "{\"accessibility_trusted\":true,\"screen_capture_preflight\":true,\"bundle_id\":\"wrong\",\"pid\":123}", "{\"accessibility_trusted\":true,\"screen_capture_preflight\":true,\"bundle_id\":\"open330.haejo.helper\",\"pid\":0}", "{\"accessibility_trusted\":\"true\",\"screen_capture_preflight\":true,\"bundle_id\":\"open330.haejo.helper\",\"pid\":123}", "not json"] {
   assert(!state.receive(json(text),expected:"open330.haejo.helper"))
   assert(!state.accessibility && !state.screen)
  }
  for ax in [false, true] {
   for screen in [false, true] {
    let receipt = "{\"accessibility_trusted\":\(ax),\"screen_capture_preflight\":\(screen),\"bundle_id\":\"open330.haejo.helper\",\"pid\":123}"
    assert(state.receive(json(receipt),expected:"open330.haejo.helper"))
    assert(state.ready == ax)
    assert(state.captureReady == (ax && screen))
   }
  }
  // macOS 27.3: the grant can be on without the first task's app.
  for (extra, refused) in [("", false), (",\"first_task_app_allowed\":true", false), (",\"first_task_app_allowed\":false", true)] {
   assert(state.receive(json("{\"accessibility_trusted\":true,\"screen_capture_preflight\":true,\"bundle_id\":\"open330.haejo.helper\",\"pid\":123\(extra)}"),expected:"open330.haejo.helper"))
   assert(state.ready && state.firstTaskAppRefused == refused)
   assert(state.firstTaskHint.contains("‘TextEdit 허용’") == refused)
  }
  assert(state.ready)
  assert(!state.refresh(nil, expected: "open330.haejo.helper"))
  assert(!state.ready && !state.accessibility && !state.screen && !state.firstTaskAppRefused)
  state.accessibility = true; state.screen = true
  assert(!state.refresh(json("{}"), expected: "open330.haejo.helper"))
  assert(!state.ready)
  print("Permission state: 12 cases PASS; AX required; capture permission optional for readiness")

  let helper = URL(fileURLWithPath: "/checkout/helper/Haejo Helper.app")
  let setup = URL(fileURLWithPath: "/Applications/Haejo.app")
  assert(permissionApp(.control, helper: helper, setupApp: setup, bundledRuntime: true) == helper)
  assert(permissionApp(.screen, helper: helper, setupApp: setup, bundledRuntime: true) == setup)
  assert(permissionApp(.control, helper: helper, setupApp: setup, bundledRuntime: false) == helper)
  assert(permissionApp(.screen, helper: helper, setupApp: setup, bundledRuntime: false) == helper)
  print("Permission owner: standalone screen uses outer app; AX and checkout use helper PASS")

  // Asked in order; nothing left to ask once both are on.
  var order = SetupState()
  assert(order.nextNeeded == .control)
  order.accessibility = true; assert(order.nextNeeded == .screen)
  order.screen = true; assert(order.nextNeeded == nil)

  // A watch ends on the grant it waits for, or on its own after the limit.
  let start = Date(timeIntervalSince1970: 1000)
  let watch = PermissionWatch(permission: .screen, started: start)
  var waiting = SetupState(); waiting.accessibility = true
  assert(watch.shouldContinue(at: start.addingTimeInterval(5), state: waiting))
  assert(!watch.shouldContinue(at: start.addingTimeInterval(PermissionWatch.limit), state: waiting))
  waiting.screen = true
  assert(!watch.shouldContinue(at: start.addingTimeInterval(5), state: waiting))
  // The per-app pane grants before its sheet is done; only that one is held.
  func version(_ major: Int, _ minor: Int) -> OperatingSystemVersion { .init(majorVersion: major, minorVersion: minor, patchVersion: 1) }
  assert(!controlIsPerApp(version(26, 5)) && !controlIsPerApp(version(27, 2)))
  assert(controlIsPerApp(version(27, 3)) && controlIsPerApp(version(28, 0)))
  assert(Permission.control.location(perApp: true).contains("System & App Protection Override"))
  assert(Permission.control.location(perApp: false).contains("Device Control and Data Access"))
  let control = PermissionWatch(permission: .control, started: start)
  assert(control.shouldHold(perApp: true, dialogOpen: true))
  assert(!control.shouldHold(perApp: true, dialogOpen: false))
  assert(!control.shouldHold(perApp: false, dialogOpen: true))
  assert(!watch.shouldHold(perApp: true, dialogOpen: true))
  // Working in Settings outlasts the usual limit, but not forever.
  let late = start.addingTimeInterval(PermissionWatch.limit)
  assert(!control.shouldContinue(at: late, state: SetupState()))
  var busy = control; busy.used(at: late)
  assert(busy.shouldContinue(at: late.addingTimeInterval(PermissionWatch.limit - 1), state: SetupState()))
  assert(!busy.shouldContinue(at: late.addingTimeInterval(PermissionWatch.limit), state: SetupState()))
  let end = start.addingTimeInterval(PermissionWatch.longest); busy.used(at: end)
  assert(!busy.shouldContinue(at: end, state: SetupState()))
  print("Permission watch: order, grant, open sheet and time limit PASS")

  // The helper panel sits beside System Settings and never off screen.
  let screen = CGRect(x: 0, y: 0, width: 1440, height: 900)
  let panel = CGSize(width: 260, height: 300)
  let right = accessoryOrigin(settings: CGRect(x: 300, y: 200, width: 700, height: 600), panel: panel, screen: screen)
  assert(right.x == 1012 && right.y == 500)
  let left = accessoryOrigin(settings: CGRect(x: 700, y: 200, width: 700, height: 600), panel: panel, screen: screen)
  assert(left.x == 428)
  let inside = accessoryOrigin(settings: CGRect(x: 100, y: 0, width: 1300, height: 900), panel: panel, screen: screen)
  assert(inside.x == 0 && inside.y == 600)
  // A small display (1024 pt, macOS 27.3): the + under the list's left end and
  // the sheet that chooses apps stay clear of the guide.
  let small = CGRect(x: 0, y: 0, width: 1024, height: 768), guide = CGSize(width: 300, height: 560)
  let settingsPane = CGRect(x: 142, y: 86, width: 740, height: 624)
  let edge = accessoryOrigin(settings: settingsPane, panel: guide, screen: small)
  assert(edge.x == 0 && edge.x + guide.width <= settingsPane.minX + settingsSidebarWidth)
  assert(!guideCovers(CGRect(origin: edge, size: guide), dialogs: [CGRect(x: 421, y: 200, width: 459, height: 342)]))
  // Settings against the left edge: the other side covers less of the list.
  assert(accessoryOrigin(settings: CGRect(x: 0, y: 86, width: 740, height: 624), panel: guide, screen: small).x == 724)
  // A file panel wider than Settings: the guide moves clear of it, not away.
  let desk = CGRect(x: 0, y: 0, width: 1440, height: 900), middle = CGRect(x: 350, y: 150, width: 740, height: 624)
  let files = CGRect(x: 280, y: 250, width: 850, height: 450)
  let beside = accessoryOrigin(settings: middle, panel: guide, screen: desk)
  assert(guideCovers(CGRect(origin: beside, size: guide), dialogs: [files]))
  let clear = accessoryOrigin(settings: middle, panel: guide, screen: desk, dialogs: [files])
  assert(clear == CGPoint(x: 1140, y: beside.y))
  // Back beside Settings when the panel closes; a dialog elsewhere moves nothing.
  assert(accessoryOrigin(settings: middle, panel: guide, screen: desk, dialogs: []) == beside)
  assert(accessoryOrigin(settings: middle, panel: guide, screen: desk, dialogs: [CGRect(x: 500, y: 300, width: 300, height: 200)]) == beside)
  // No clear spot on a small display: the usual place, which then hides.
  let wide = CGRect(x: 100, y: 100, width: 824, height: 560)
  assert(accessoryOrigin(settings: settingsPane, panel: guide, screen: small, dialogs: [wide]) == edge)
  assert(guideCovers(CGRect(origin: edge, size: guide), dialogs: [wide]))
  for settings in [CGRect(x: -400, y: 850, width: 700, height: 600), CGRect(x: 1300, y: -500, width: 700, height: 600)] {
    let p = accessoryOrigin(settings: settings, panel: panel, screen: screen)
    assert(p.x >= 0 && p.x + panel.width <= 1440 && p.y >= 0 && p.y + panel.height <= 900)
  }
  let flipped = cocoaRect(fromWindowList: CGRect(x: 10, y: 100, width: 700, height: 600), primaryHeight: 900)
  assert(flipped == CGRect(x: 10, y: 200, width: 700, height: 600))
  print("Accessory placement: right, left, inside, clamped, flipped PASS")

  // Settings may not exist yet; a Touch ID/password dialog is never an anchor.
  let mainWindow = SettingsWindowCandidate(id: 10, bounds: CGRect(x: 100, y: 100, width: 700, height: 600))
  let password = SettingsWindowCandidate(id: 11, bounds: CGRect(x: 300, y: 200, width: 440, height: 260))
  assert(settingsMainWindow([], anchoredID: nil) == nil)
  assert(settingsMainWindow([password], anchoredID: nil) == nil)
  assert(settingsMainWindow([password, mainWindow], anchoredID: nil)?.id == 10)
  let largeModal = SettingsWindowCandidate(id: 12, bounds: CGRect(x: 0, y: 0, width: 800, height: 650))
  assert(settingsMainWindow([largeModal, mainWindow], anchoredID: 10)?.id == 10)
  assert(settingsMainWindow([password, largeModal], anchoredID: 10) == nil)
  let moved = SettingsWindowCandidate(id: 10, bounds: CGRect(x: 500, y: 300, width: 700, height: 600))
  assert(settingsMainWindow([password, moved], anchoredID: 10)?.bounds == moved.bounds)
  let reopened = SettingsWindowCandidate(id: 20, bounds: mainWindow.bounds)
  assert(settingsMainWindow([reopened], anchoredID: 10)?.id == 20)
  assert(settingsMainWindow([password, reopened], anchoredID: 10) == nil)
  assert(settingsDialogs([password, mainWindow], main: 10) == [password.bounds])
  assert(settingsDialogs([largeModal, mainWindow], main: 10) == [largeModal.bounds])
  assert(settingsDialogs([mainWindow], main: 10).isEmpty)
  // The file panel as macOS 27.3 reports it: 880x448 at the modal level, never the main window.
  let filePanel = SettingsWindowCandidate(id: 13, bounds: CGRect(x: 360, y: 191, width: 880, height: 448), layer: 8)
  assert(settingsWindowLayers == [0, 8])
  assert(settingsMainWindow([filePanel, mainWindow], anchoredID: nil)?.id == 10)
  assert(settingsMainWindow([filePanel], anchoredID: nil) == nil)
  assert(settingsDialogs([filePanel, mainWindow], main: 10) == [filePanel.bounds])
  assert(guideCovers(CGRect(x: 200, y: 200, width: 300, height: 480), dialogs: [password.bounds]))
  assert(!guideCovers(CGRect(x: 812, y: 100, width: 300, height: 480), dialogs: [password.bounds]))
  print("Settings anchor: delayed window, password-only, modal front, lost anchor and movement PASS")

  // Real isolated filesystem layouts: readiness must follow the installed
  // links, including another version, partial installs and foreign files.
  let fm = FileManager.default
  let temp = fm.temporaryDirectory.appendingPathComponent("haejo-connection-check-" + UUID().uuidString)
  defer { try? fm.removeItem(at: temp) }
  let root = temp.appendingPathComponent("runtime"), home = temp.appendingPathComponent("home")
  func directory(_ path: URL) { try! fm.createDirectory(at: path, withIntermediateDirectories: true) }
  directory(root.appendingPathComponent("launcher")); directory(root.appendingPathComponent("skill/ko"))
  try! Data("fixture".utf8).write(to: root.appendingPathComponent("launcher/haejo"))
  try! Data("---\nname: haejo\n---\n".utf8).write(to: root.appendingPathComponent("skill/SKILL.md"))
  func status(_ environment: [String:String] = [:]) -> AgentConnection { agentConnection(root: root, home: home, environment: environment) }
  assert(status() == .missing)
  let targets = [(".local/bin/haejo", "launcher/haejo"),
                 (".claude/skills/haejo", "skill"), (".codex/skills/haejo", "skill"),
                 (".claude/skills/해줘", "skill/ko"), (".codex/skills/해줘", "skill/ko")]
  for (name, destination) in targets {
    let link = home.appendingPathComponent(name); directory(link.deletingLastPathComponent())
    try! fm.createSymbolicLink(at: link, withDestinationURL: root.appendingPathComponent(destination))
  }
  assert(status() == .current)
  let canonicalRoot = URL(fileURLWithPath: root.path, isDirectory: true)
  let canonicalHome = URL(fileURLWithPath: home.path, isDirectory: true)
  let repeatedProfile = ["CODEX_HOME": home.appendingPathComponent(".codex").path + "/"]
  assert(agentConnection(root: canonicalRoot, home: canonicalHome, environment: repeatedProfile) == .current)
  assert(agentConnectionLinks(root: canonicalRoot, home: canonicalHome, environment: repeatedProfile).count == 5)
  assert(status(["HAEJO_BIN_DIR":""]) == .current)
  let codex = home.appendingPathComponent(".codex/skills/haejo")
  try! fm.removeItem(at: codex); assert(status() == .missing)
  let previous = temp.appendingPathComponent("previous/skill"); directory(previous)
  try! Data("---\nname: haejo\n---\n".utf8).write(to: previous.appendingPathComponent("SKILL.md"))
  try! fm.createSymbolicLink(at: codex, withDestinationURL: previous); assert(status() == .other)
  try! fm.removeItem(at: codex); directory(codex)
  try! Data("foreign skill".utf8).write(to: codex.appendingPathComponent("SKILL.md")); assert(status() == .conflict)
  try! fm.removeItem(at: codex); try! fm.createSymbolicLink(at: codex, withDestinationURL: root.appendingPathComponent("skill"))
  assert(status(["CODEX_HOME":temp.appendingPathComponent("profile").path]) == .missing)
  let timings = (0..<50).map { _ -> Double in
    let began = ProcessInfo.processInfo.systemUptime
    assert(status() == .current)
    return (ProcessInfo.processInfo.systemUptime - began) * 1000
  }.sorted()
  print(String(format: "Connection readback: 50 local samples, median %.3f ms, max %.3f ms; no process launch", timings[25], timings[49]))
  let command = home.appendingPathComponent(".local/bin/haejo")
  let previousRoot = previous.deletingLastPathComponent()
  directory(previousRoot.appendingPathComponent(".venv/bin"))
  for name in ["haejo"] {
    let entry = previousRoot.appendingPathComponent(".venv/bin/" + name)
    try! Data("fixture".utf8).write(to: entry)
    try! fm.removeItem(at: command); try! fm.createSymbolicLink(at: command, withDestinationURL: entry)
    assert(status() == .other)
  }
  try! fm.removeItem(at: command); try! Data("foreign command".utf8).write(to: command)
  assert(status() == .conflict)
  let conflicts = agentConnectionReport(root: root, home: home, environment: [:]).filter { $0.1 == .conflict }
  assert(conflicts.count == 1 && conflicts[0].0 == command)
  assert(String(data: try! Data(contentsOf: command), encoding: .utf8) == "foreign command")
  print("Agent connection: 13 isolated checks PASS; canonical directory URLs and repeated profiles included")
 }
}
