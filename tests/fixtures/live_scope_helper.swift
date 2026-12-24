// A synthetic window for tests/test_live_window_scope.py. Everything that
// decides (serve's switch, ParallelSession, the window scope check, handle's
// head, liveObserve's scroll branch, act's gates, liveScrollAct) is the real
// source, cut at test time. Only the outside is made up here: the AX calls
// answer from `world`, and leases, the outline and the menu card are inert.
// Nothing is read from or sent to any app or screen.
import AppKit
import ApplicationServices
import Foundation

let appPID: pid_t = 4242
let windowNumber: CGWindowID = 77
let start = 1234.5
let bundle = "com.example.live"
let epoch = String(repeating: "ab", count: 16)

// MARK: The synthetic AX world. An element is told apart by the number it was made with.
func made(_ id: pid_t) -> AXUIElement { AXUIElementCreateApplication(id) }
let window = made(9001), area = made(9002), bar = made(9003), content = made(9004)
let field = made(9005), button = made(9006), foreignWindow = made(9007), foreignArea = made(9008), sheet = made(9009)
var world: [pid_t: [String: CFTypeRef]] = [:]
var writes: [(id: pid_t, name: String, value: Double)] = []

func id(_ element: AXUIElement) -> pid_t {
    for known in [appPID, 9001, 9002, 9003, 9004, 9005, 9006, 9007, 9008, 9009] where CFEqual(element, made(known)) { return known }
    return -1
}
func box(_ x: Double, _ y: Double, _ w: Double, _ h: Double) -> [String: CFTypeRef] {
    var origin = CGPoint(x: x, y: y), size = CGSize(width: w, height: h)
    return ["AXPosition": AXValueCreate(.cgPoint, &origin)!, "AXSize": AXValueCreate(.cgSize, &size)!]
}
func node(_ role: String, parent: AXUIElement?, _ frame: [String: CFTypeRef], _ more: [String: CFTypeRef] = [:],
          window owner: AXUIElement? = window) -> [String: CFTypeRef] {
    var out = frame.merging(more) { $1 }
    out["AXRole"] = role as CFString
    if let parent { out["AXParent"] = parent }
    if let owner { out["AXWindow"] = owner }
    return out
}
func resetWorld(web: Bool) {
    writes = []
    let app = made(appPID)
    world = [
        appPID: ["AXRole": "AXApplication" as CFString, "AXFocusedWindow": window],
        9001: node("AXWindow", parent: app, box(0, 0, 800, 600), ["AXChildren": [area, field, button] as CFArray], window: nil),
        9002: node("AXScrollArea", parent: window, box(0, 100, 800, 500), ["AXChildren": [bar, content] as CFArray]),
        9003: node("AXScrollBar", parent: area, box(785, 100, 15, 500),
                   ["AXOrientation": "AXVerticalOrientation" as CFString, "AXValue": NSNumber(value: 0.42), "AXEnabled": kCFBooleanTrue]),
        9004: node(web ? "AXWebArea" : "AXTextArea", parent: area, box(0, 100, 785, 500),
                   web ? ["AXURL": URL(string: "http://127.0.0.1:9123/long")! as CFURL] : [:]),
        9005: node("AXTextField", parent: web ? content : window, box(10, 10, 100, 24)),
        9006: node("AXButton", parent: web ? content : window, box(120, 10, 60, 24)),
        9007: node("AXWindow", parent: app, box(0, 0, 800, 600), window: nil),
        9008: node("AXScrollArea", parent: foreignWindow, box(0, 100, 800, 500), window: foreignWindow),
        9009: node("AXSheet", parent: window, box(100, 100, 400, 300)),
    ]
}
func AXUIElementCopyAttributeValue(_ el: AXUIElement, _ key: CFString, _ out: UnsafeMutablePointer<CFTypeRef?>) -> AXError {
    guard let value = world[id(el)]?[key as String] else { return .attributeUnsupported }
    out.pointee = value; return .success
}
func AXUIElementCopyMultipleAttributeValues(_ el: AXUIElement, _ keys: CFArray, _ options: AXCopyMultipleAttributeOptions,
                                            _ out: UnsafeMutablePointer<CFArray?>) -> AXError {
    guard let row = world[id(el)] else { return .invalidUIElement }
    out.pointee = (keys as! [String]).map { key -> CFTypeRef in
        if let value = row[key] { return value }
        var error = AXError.attributeUnsupported
        return AXValueCreate(.axError, &error)!
    } as CFArray
    return .success
}
func AXUIElementCopyAttributeValues(_ el: AXUIElement, _ key: CFString, _ from: CFIndex, _ most: CFIndex,
                                    _ out: UnsafeMutablePointer<CFArray?>) -> AXError {
    guard let list = world[id(el)]?[key as String] else { return .noValue }
    out.pointee = (list as! CFArray); return .success
}
func AXUIElementCopyElementAtPosition(_ app: AXUIElement, _ x: Float, _ y: Float, _ out: UnsafeMutablePointer<AXUIElement?>) -> AXError {
    out.pointee = content; return .success
}
func AXUIElementCopyActionNames(_ el: AXUIElement, _ out: UnsafeMutablePointer<CFArray?>) -> AXError {
    out.pointee = (id(el) == 9006 ? ["AXPress"] : []) as CFArray; return .success
}
func AXUIElementGetPid(_ el: AXUIElement, _ out: UnsafeMutablePointer<pid_t>) -> AXError { out.pointee = appPID; return .success }
func AXUIElementIsAttributeSettable(_ el: AXUIElement, _ key: CFString, _ out: UnsafeMutablePointer<DarwinBoolean>) -> AXError {
    out.pointee = DarwinBoolean(id(el) == 9003); return .success
}
func AXUIElementSetMessagingTimeout(_ el: AXUIElement, _ seconds: Float) -> AXError { .success }
func AXUIElementSetAttributeValue(_ el: AXUIElement, _ key: CFString, _ value: CFTypeRef) -> AXError {
    writes.append((id(el), key as String, (value as? NSNumber)?.doubleValue ?? -1))
    world[id(el)]?[key as String] = value; return .success
}

// MARK: The rest of the helper, inert.
struct AbortState { var source = "menu"; var isStopped = false }
var abortState = AbortState()
var latestObsID = "", latestElements: [AXUIElement] = [], latestTargetPID: pid_t = -1, latestTargetName = ""
var latestProcessStart: Double?, latestDocumentToken: String?, latestContinuation: String?
var pendingSelect: Int?, spentMenu: Int?, savePanelTokens: [Int] = []
struct WindowListingDiagnostic { var status = "ok"; var axError = 0 }
/// macOS 27.3 refuses this app: AXWindows fails with kAXErrorAPIDisabled.
var appRefused = false
func pid(forBundle target: String) -> pid_t? { target == bundle ? appPID : nil }
func nativeProcessStartIdentity(_ pid: pid_t) -> Double? { pid == appPID ? start : nil }
func nativeFrontmostProcessPID() -> pid_t? { appPID }
func nativeWindowID(_ element: AXUIElement) -> CGWindowID? { CFEqual(element, window) ? windowNumber : nil }
func realWindows(of app: AXUIElement, diagnostic: inout WindowListingDiagnostic) -> [AXUIElement] {
    if appRefused { diagnostic.status = "ax_error"; diagnostic.axError = -25211; return [] }
    return [window]
}
func realWindows(of app: AXUIElement) -> [AXUIElement] { [window] }
func windowAbsenceReason(_ pid: pid_t, _ id: UInt32) -> String { "gone" }
func serverWindows(_ pid: pid_t) -> [UInt32: Bool] { [windowNumber: true] }
func liveCoverRows(_ id: CGWindowID) -> [[String: Any]]? {
    [[kCGWindowNumber as String: Int(windowNumber), kCGWindowOwnerPID as String: Int(appPID), kCGWindowLayer as String: 0,
      kCGWindowAlpha as String: 1.0, kCGWindowIsOnscreen as String: true,
      kCGWindowBounds as String: ["X": 0, "Y": 0, "Width": 800, "Height": 600]]]
}
func liveReadStopped() -> Bool { abortState.isStopped }
final class HaejoScopeLease {
    static let frontScope = "front"
    var task: String?, acting = false, holderPID: pid_t = 0, partClaim: (() -> (task: String, left: Int)?)?
    static func isTask(_ text: String) -> Bool { true }
    static func holder(_ scope: String) -> [String: Any]? { nil }
    static func renew(_ scope: String, task: String, _ when: ([String: Any]) -> Bool) {}
}
enum WindowClaims {
    static func scope(_ pid: pid_t, _ start: Double, _ id: CGWindowID) -> String { "window" }
    static func list(_ pid: pid_t, _ start: Double, _ id: CGWindowID, task: String) {}
    static func foreign(bundle: String, task: String?) -> (scope: String, claim: (task: String, left: Int))? { nil }
}
final class FrontClaim {
    init?(task: String, deadline: Double?) {}
    func raised(bundle: String) {}
}
func releaseTaskFront(_ task: String) -> [String: Any] { [:] }
func actingRequest(_ msg: [String: Any]) -> Bool { msg["type"] as? String == "act" }
func leaseWaitSeconds(_ raw: Any?) -> Double { 10 }
func busyRefusal(_ code: String, _ scope: String) -> [String: Any] { parallelRefusal(code) }
func waitForResource(_ lease: HaejoScopeLease, _ scope: String, shared: Bool = false, deadline: Double? = nil,
                     cancelled: () -> Bool = { false }) -> Bool { true }
var webInputLeaseHeld = false
func ensureVisibleControl(forPID pid: pid_t, windowless: Bool = false) -> Bool { true }
func indicatorRefusal(_ kind: String? = nil) -> [String: Any] { ["type": "error", "error": "indicator", "effect": "not_started"] }
enum NativeApproval {
    static var callerGone: () -> Bool = { false }
    static func takeWaited() -> Double { 0 }
    static func gate(name: String, action: [String: Any], pid: pid_t, anchor: () -> AXUIElement?, observe: () -> Int) -> [String: Any]? { nil }
    static func observe(name: String, action: [String: Any], element: AXUIElement?, pid: pid_t) -> Int { 0 }
}
struct DocumentPin { let selectedPath: String? }
var documentTokens: [(token: String, document: DocumentPin)] = []
enum DocumentError: Error { case fail(String) }
func documentCheckAbort() throws {}
func documentWindowForToken(_ target: String, _ token: String) throws -> AXUIElement { throw DocumentError.fail("none") }
func validateDocumentObservation(_ target: String) throws {}
func documentScopedSaveAction(_ action: [String: Any], selectedPath: String?) -> Bool { false }
func documentIsWholeNumber(_ raw: Any?) -> NSNumber? { raw as? NSNumber }
func nativeOpeningParametersProblem(_ action: [String: Any]) -> String? { nil }
func nativeSelectionParametersProblem(_ action: [String: Any]) -> String? { nil }
func haejoTargetBundle(_ pid: pid_t) -> String? { bundle }
func haejoTargetBuild(_ pid: pid_t) -> HaejoLiveOwnUI.Build { .ordinary }
func elementAtPoint(_ point: CGPoint, pid: pid_t) -> AXUIElement? { nil }
func mismatch(_ want: [String: Any], element: AXUIElement?, pid: pid_t) -> String? { nil }

// MARK: The runs.
var ends: [Int32] = [0, 0]
precondition(socketpair(AF_UNIX, SOCK_STREAM, 0, &ends) == 0)
func json(_ text: String) -> [String: Any] { try! JSONSerialization.jsonObject(with: Data(text.utf8)) as! [String: Any] }

/// One helper connection, answered as `serve` answers it.
final class Client {
    let live = HaejoLiveConnection(epochs: HaejoLiveEpochs())
    let session = ParallelSession()
    func send(_ msg: [String: Any]) -> [String: Any] {
        let wire = json(String(data: try! JSONSerialization.data(withJSONObject: msg), encoding: .utf8)!)
        let out = serveOne(wire, live: live, session: session, fd: ends[0])!
        return try! JSONSerialization.jsonObject(with: out) as! [String: Any]
    }
    deinit { ParallelWindowState.shared.current = nil }
}
let scoped: [String: Any] = ["target": bundle, "window_scope_id": Int(windowNumber)]
let liveKeys: [String: Any] = ["live_epoch": epoch, "live_pid": Int(appPID)]
func scrollObserve(_ client: Client) -> [String: Any] {
    client.send(scoped.merging(liveKeys) { $1 }.merging(["type": "observe", "require_window": true, "live_scroll": true]) { $1 })
}
func act(_ action: [String: Any], obs: String, binding: String?) -> [String: Any] {
    var msg = scoped.merging(["type": "act", "obs_id": obs, "action": action]) { $1 }
    if let binding { msg.merge(liveKeys) { $1 }; msg["live_binding"] = binding }
    return msg
}
/// Observe, then (after `change`) the approved scroll to 520.
func scroll(web: Bool, to: Int = 520, change: ([String: Any]) -> Void = { _ in }, obs: String? = nil,
            index: Int? = nil) -> [String: Any] {
    resetWorld(web: web)
    let client = Client()
    let seen = scrollObserve(client)
    let block = (seen["live"] as? [String: Any])?["scroll"] as? [String: Any] ?? [:]
    change(seen)
    let reply = client.send(act(["name": "scroll_vertical", "element_index": index ?? block["index"] as? Int ?? 0, "to": to],
                                obs: obs ?? seen["obs_id"] as? String ?? "", binding: block["binding"] as? String ?? "none"))
    return ["status": block["status"] ?? "none", "reply": reply,
            "writes": writes.map { ["id": Int($0.id), "name": $0.name, "value": $0.value] as [String: Any] }]
}
/// The real scope check as an admitted Live act of an ordinary observation reaches it.
func scopeOnly(_ element: AXUIElement, _ action: [String: Any], web: Bool, approved: [String: Any]? = nil,
               change: () -> Void = {}) -> String {
    resetWorld(web: web); change(); defer { appRefused = false }
    latestObsID = "o1"; latestElements = [element]; latestTargetPID = appPID
    let connection = HaejoLiveConnection(epochs: HaejoLiveEpochs())
    let request = HaejoLiveRequest(epoch: epoch, pid: appPID, target: bundle, binding: String(repeating: "c", count: 64),
                                   action: HaejoLiveConnection.action(approved ?? action))
    var msg = act(action, obs: "o1", binding: nil)
    let context = HaejoLiveContext(connection, request)
    msg[HaejoLiveContext.key] = context
    let scope = ParallelWindowScope(pid: appPID, id: windowNumber, start: start, window: window)
    var said = "allowed"
    _ = HaejoLiveInFlight.shared.serving(context) { () -> [String: Any] in
        said = windowScopeActionProblem(msg, scope) ?? "allowed"; return [:]
    }
    return said
}
/// An ordinary (not Live) window-scoped act, as a parallel run sends it.
func ordinaryAct(_ action: [String: Any]) -> [String: Any] {
    resetWorld(web: true)
    let client = Client()
    _ = client.send(scoped.merging(["type": "observe"]) { $1 })
    latestObsID = "o1"; latestElements = [area]; latestTargetPID = appPID
    return client.send(act(action, obs: "o1", binding: nil))
}
/// A window-scoped read of an app macOS does not let the helper control.
func refusedRead() -> [String: Any] {
    resetWorld(web: true); appRefused = true; defer { appRefused = false }
    return Client().send(scoped.merging(["type": "observe"]) { $1 })
}
let amount: [String: Any] = ["name": "set_value", "element_index": 0, "value": "12000"]
let press: [String: Any] = ["name": "click", "element_index": 0]
let vertical: [String: Any] = ["name": "scroll_vertical", "element_index": 0, "to": 520]
func openSheet() { world[9001]?["AXSheets"] = [sheet] as CFArray }

var out: [String: Any] = [:]
out["native"] = scroll(web: false)
out["web"] = scroll(web: true)
out["top"] = scroll(web: false, to: 0)
out["sheet"] = scroll(web: false, change: { _ in openSheet() })
out["modal"] = scroll(web: false, change: { _ in world[9001]?["AXModal"] = kCFBooleanTrue })
out["old_observation"] = scroll(web: false, obs: "s0")
out["bad_index"] = scroll(web: false, index: 5)
out["moved"] = scroll(web: false, change: { _ in world[9003]?["AXValue"] = NSNumber(value: 0.6) })
out["other_window"] = scroll(web: false, change: { _ in world[9002]?["AXWindow"] = foreignWindow })
out["not_an_area"] = scroll(web: false, change: { _ in latestElements = [button] })
out["ordinary"] = ordinaryAct(vertical)
out["refused"] = refusedRead()
out["scope"] = [
    "refused": scopeOnly(field, amount, web: true, change: { appRefused = true }),
    "scroll": scopeOnly(area, vertical, web: false),
    "amount_native": scopeOnly(field, amount, web: false), "amount_web": scopeOnly(field, amount, web: true),
    "amount_sheet": scopeOnly(field, amount, web: true, change: openSheet),
    "submit_web": scopeOnly(button, press, web: true), "submit_native": scopeOnly(button, press, web: false),
    "submit_sheet": scopeOnly(button, press, web: true, change: openSheet),
    // The scroll beside a Live request that was admitted for something else.
    "scroll_as_amount": scopeOnly(area, vertical, web: false, approved: amount),
    "scroll_other_area": scopeOnly(area, vertical, web: false, approved: ["name": "scroll_vertical", "element_index": 1, "to": 520]),
    "scroll_foreign_window": scopeOnly(foreignArea, vertical, web: false),
]
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
