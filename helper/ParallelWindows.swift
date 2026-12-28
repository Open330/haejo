import Foundation
import AppKit
import ApplicationServices
import Darwin

struct ParallelWindowScope {
    let pid: pid_t
    let id: CGWindowID
    let start: Double
    let window: AXUIElement
}
final class ParallelWindowState: @unchecked Sendable {
    static let shared = ParallelWindowState()
    private let lock = NSLock()
    private var requestEnd:Double?
    var requestDeadline:Double? {
        get { lock.lock();defer { lock.unlock() };return requestEnd }
        set { lock.lock();requestEnd=newValue;lock.unlock() }
    }
    private var ownsForeground=false
    var foregroundOwned:Bool {
        get { lock.lock();defer { lock.unlock() };return ownsForeground }
        set { lock.lock();ownsForeground=newValue;lock.unlock() }
    }
    private var taskID:String?
    /// The task of the request being served; nil for a command without one.
    var requestTask:String? {
        get { lock.lock();defer { lock.unlock() };return taskID }
        set { lock.lock();taskID=newValue;lock.unlock() }
    }
    private var value: ParallelWindowScope?
    var current: ParallelWindowScope? {
        get { lock.lock(); defer { lock.unlock() }; return value }
        set { lock.lock(); value = newValue; lock.unlock() }
    }
}
func parallelRefusal(_ code: String) -> [String:Any] {
    var reply:[String:Any]=["type":"error","error":code,"effect":"not_started","retryable":code.hasSuffix("busy")]
    if code=="app_control_not_allowed" { reply["detail"]=appControlRefusedDetail;reply["hint"]=appControlRefusedHint }
    return reply
}
func windowScopePointerRefusal() -> [String:Any]? {
    ParallelWindowState.shared.current == nil ? nil : parallelRefusal("window_scope_requires_ax")
}
/// An admitted Live scroll act and nothing else: the marker `serve` attached
/// to the request being served right now (JSON cannot make one), naming this
/// same area. A flow or a parallel run never has it.
func windowScopeLiveScroll(_ msg:[String:Any]) -> Bool {
    let (route,context)=HaejoLiveContext.route(msg,inFlight:HaejoLiveInFlight.shared.current)
    guard route == .live,case .scrollVertical(let index,_)?=context?.request.action,
          let action=msg["action"] as? [String:Any],action["name"] as? String==HaejoLiveScroll.actionName,
          HaejoLive.wholeNumber(action["element_index"])==index else { return false }
    return true
}
func windowScopeActionProblem(_ msg:[String:Any], _ scope:ParallelWindowScope) -> String? {
    guard ["observe","act","probe","tab_select"].contains(msg["type"] as? String ?? ""),
          msg["document_token"] == nil else { return "window_scope_requires_app" }
    guard msg["type"] as? String == "act" else { return nil }
    guard msg["credential_origin"] == nil, msg["sensitive_input_authorized"] == nil, msg["save_panel_token"] == nil,
          let action=msg["action"] as? [String:Any],
          let name=action["name"] as? String,
          ["read","click","set_value","type_text","select_option","scroll","choose_files"].contains(name) || windowScopeLiveScroll(msg), action["point"] == nil,
          let raw=action["element_index"] as? NSNumber,
          CFGetTypeID(raw) != CFBooleanGetTypeID(), raw.doubleValue==Double(raw.intValue),
          latestObsID==msg["obs_id"] as? String, latestTargetPID==scope.pid,
          latestElements.indices.contains(raw.intValue),
          nativeProcessStartIdentity(scope.pid)==scope.start else { return "window_scope_requires_ax" }
    var diagnostic=WindowListingDiagnostic()
    let windows=realWindows(of:AXUIElementCreateApplication(scope.pid),diagnostic:&diagnostic)
    if appControlRefused(diagnostic) { return "app_control_not_allowed" }
    guard diagnostic.status=="ok",let window=windows.first(where:{nativeWindowID($0)==scope.id && CFEqual($0,scope.window)})
    else { return "window_scope_lost" }
    // A sheet/modal can affect the whole application's responder chain.
    if name != "read", windows.contains(where: {
        (attr($0,kAXModalAttribute as String) as? Bool)==true ||
        !(attr($0,"AXSheets") as? [AXUIElement] ?? []).isEmpty
    }) { return "window_scope_requires_app" }
    let element=latestElements[raw.intValue]
    do { try documentValidateElement(element,window:window) }
    catch { return "window_scope_changed" }
    // Page content in this window: its <select>, its pointer-only controls
    // and its typed text stay in the window's own session (WebInput.swift
    // takes the shared input lease for anything past accessibility).
    let role=str(element,kAXRoleAttribute as String) ?? ""
    let web=webAreaAncestor(element) != nil
    // Live's approved scroll writes this area's own bar once, native or web
    // (liveScrollAct checks area, bar and binding again before the write).
    if name==HaejoLiveScroll.actionName { return role==HaejoLiveScroll.areaRole ? nil : "window_scope_requires_app" }
    // Scrolling writes this window's own scroll bar value. Outside a page:
    // only the one vertical bar of the native scroll area that governs the
    // observed element, proved inside this exact window (act() proves it again
    // right before the write).
    if name=="scroll" {
        if web { return nil }
        guard WindowScopedNativeScroll.parametersAllowed(action) else { return "window_scope_requires_app" }
        guard windowScopeNativeScrollBar(element,window:window,pid:scope.pid) != nil else {
            return windowScopeScrollStop() ?? "window_scope_requires_app"
        }
        return nil
    }
    if name=="select_option" {
        return web && role=="AXPopUpButton" ? nil : "window_scope_requires_app"
    }
    if name=="click" || name=="choose_files" {
        if name=="click" && action["route"] != nil { return web ? nil : "window_scope_requires_app" }
        // A page's <select> reaches the click case, which names select_option.
        if name=="click" && web && role=="AXPopUpButton" { return nil }
        if ["AXPopUpButton","AXMenuItem","AXMenu","AXMenuButton"].contains(role) || (role=="AXComboBox" && !web) {
            return "window_scope_requires_app"
        }
        var names: CFArray?
        guard AXUIElementCopyActionNames(element,&names) == .success,
              (names as? [String] ?? []).contains(kAXPressAction as String) else {
            return "window_scope_requires_ax"
        }
    }
    if ["set_value","type_text"].contains(name),
       !["AXTextField","AXTextArea","AXSearchField"].contains(role),
       !(web && (name=="set_value" ? ["AXPopUpButton","AXComboBox","AXDateTimeArea"] : ["AXComboBox"]).contains(role)) {
        return "window_scope_requires_app"
    }
    return nil
}

// MARK: - Window-scoped native scroll
//
// A real-Mac run (round 8) pinned `--window-id` to a fixture window and asked
// for an accessibility scroll of its own NSScrollView; the scope refused every
// non-page scroll. The one shape allowed now: the vertical scroll bar of the
// scroll area that encloses the observed element, a direct child of that area,
// enabled, with a writable 0...1 value, in the pinned window and owned by the
// pinned process. No pointer, point, wheel, horizontal bar, title match or
// fallback; anything unproved keeps the old refusal.

// BEGIN WindowScopedNativeScroll
// Foundation only, so a test can compile this section alone with synthetic nodes.

/// One child scroll bar of the candidate area, as read.
struct ScopedScrollBarRead<Node> {
    let node: Node
    let owned: Bool
    let parentIsArea: Bool
    let orientation: String?
    /// nil when AXEnabled was missing or not a boolean.
    let enabled: Bool?
    let settable: Bool
    /// nil when AXValue was missing or not a number.
    let value: Double?
}

/// One ancestor-walk step: the node's role, whether the pinned process owns
/// it, and its parent (nil when it has none or the read failed).
struct ScopedScrollNodeRead<Node> {
    let role: String
    let owned: Bool
    let parent: Node?
}

enum WindowScopedNativeScroll {
    static let keys: Set<String> = ["name", "element_index", "direction", "pages"]
    static let maxAncestors = 12
    /// Direct children of the area read at most, the same bound as
    /// `HaejoLiveScroll.maxChildren` (LiveDirective.swift); kept as its own
    /// constant so this section compiles alone. A real AppKit NSScrollView of
    /// 40 text rows plus its vertical bar has 41 children.
    static let maxChildren = 160
    /// Scroll bars among those children judged at most; more is refused.
    static let maxScrollBars = 40
    /// Reaching one of these before a scroll area means the element is not
    /// inside one in this window.
    static let boundaries: Set<String> = ["AXWindow", "AXSheet", "AXApplication", "AXWebArea",
                                          "AXMenu", "AXMenuBar", "AXPopover"]

    /// Only the element, an up/down direction (absent means down, as the
    /// scroll branch reads it) and a whole page count 1...10.
    static func parametersAllowed(_ action: [String: Any]) -> Bool {
        guard action["name"] as? String == "scroll", Set(action.keys).isSubset(of: keys),
              action["element_index"] != nil else { return false }
        if let raw = action["direction"] {
            guard let direction = raw as? String, direction == "up" || direction == "down" else { return false }
        }
        if let raw = action["pages"] {
            guard let number = raw as? NSNumber, CFGetTypeID(number) == CFNumberGetTypeID(),
                  !CFNumberIsFloatType(unsafeBitCast(number, to: CFNumber.self)),
                  number.doubleValue >= 1, number.doubleValue <= 10 else { return false }
        }
        return true
    }

    /// The first scroll area at or above `element`, every step owned and
    /// readable, no cycle, no boundary crossed, within the step budget.
    static func area<Node>(from element: Node, read: (Node) -> ScopedScrollNodeRead<Node>?,
                           same: (Node, Node) -> Bool) -> Node? {
        var node = element
        var seen: [Node] = []
        while seen.count < maxAncestors {
            guard !seen.contains(where: { same($0, node) }), let step = read(node),
                  step.owned, !step.role.isEmpty, !boundaries.contains(step.role) else { return nil }
            if step.role == "AXScrollArea" { return node }
            seen.append(node)
            guard let parent = step.parent else { return nil }
            node = parent
        }
        return nil
    }

    /// Every scroll bar of the area well formed; exactly one vertical, and
    /// that one enabled, writable and at a value in 0...1.
    static func bar<Node>(_ reads: [ScopedScrollBarRead<Node>]) -> Node? {
        guard reads.count <= maxScrollBars,
              reads.allSatisfy({ $0.owned && $0.parentIsArea &&
                  ($0.orientation == "AXVerticalOrientation" || $0.orientation == "AXHorizontalOrientation") })
        else { return nil }
        let vertical = reads.filter { $0.orientation == "AXVerticalOrientation" }
        guard vertical.count == 1, let bar = vertical.first, bar.enabled == true, bar.settable,
              let value = bar.value, value.isFinite, value >= 0, value <= 1 else { return nil }
        return bar.node
    }

    /// The area's direct children, at most `maxChildren`: every role readable
    /// (one unreadable refuses all), only `AXScrollBar` children read further
    /// and judged by `bar`. The node returned is the one `bar` proved.
    static func scan<Node>(_ kids: [Node], role: (Node) -> String?,
                           read: (Node) -> ScopedScrollBarRead<Node>) -> Node? {
        guard kids.count <= maxChildren else { return nil }
        var reads: [ScopedScrollBarRead<Node>] = []
        for kid in kids {
            guard let kidRole = role(kid) else { return nil }
            guard kidRole == "AXScrollBar" else { continue }
            reads.append(read(kid))
        }
        return bar(reads)
    }

    /// The final-write rule: the bar proved again just before the write must
    /// be the very bar the earlier proof returned; nothing else is written.
    static func sameBar<Node>(proved: Node, again: Node?, same: (Node, Node) -> Bool) -> Bool {
        guard let again else { return false }
        return same(proved, again)
    }
}
// END WindowScopedNativeScroll

/// Why a bar proof ended early, so a stop is never reported as a scope limit.
/// Stop first: callerGone is the session's cancelled(), which includes it.
func windowScopeScrollStop() -> String? {
    abortState.isStopped ? "aborted_by_user" : NativeApproval.callerGone() ? "client_disconnected" : nil
}

/// The vertical bar a window-scoped native scroll may write, or nil.
func windowScopeNativeScrollBar(_ element:AXUIElement,window:AXUIElement,pid:pid_t) -> AXUIElement? {
    guard pid>0 else { return nil }
    func owned(_ node:AXUIElement) -> Bool {
        var owner:pid_t=0
        return AXUIElementGetPid(node,&owner) == .success && owner==pid
    }
    func node(_ raw:CFTypeRef?) -> AXUIElement? {
        guard let raw,CFGetTypeID(raw)==AXUIElementGetTypeID() else { return nil }
        return (raw as! AXUIElement)
    }
    func role(_ node:AXUIElement) -> String? {
        // Stop or a gone caller ends the walk and the scan: an unreadable
        // role refuses all (area/scan), so no further AX reads follow.
        guard !abortState.isStopped,!NativeApproval.callerGone() else { return nil }
        guard let raw=attr(node,kAXRoleAttribute as String),CFGetTypeID(raw)==CFStringGetTypeID() else { return nil }
        return raw as? String
    }
    guard let area=WindowScopedNativeScroll.area(from:element,read:{ here in
              role(here).map { ScopedScrollNodeRead(role:$0,owned:owned(here),parent:node(attr(here,kAXParentAttribute as String))) }
          },same:{ CFEqual($0,$1) }),
          let areaWindow=node(attr(area,kAXWindowAttribute as String)),CFEqual(areaWindow,window),
          (try? documentValidateElement(area,window:window)) != nil,
          let kids=comboBoxChildren(area,WindowScopedNativeScroll.maxChildren) else { return nil }
    let found=WindowScopedNativeScroll.scan(kids,role:{ role($0) },read:{ kid in
        var settable=DarwinBoolean(false)
        let writable=AXUIElementIsAttributeSettable(kid,kAXValueAttribute as CFString,&settable) == .success && settable.boolValue
        let value=attr(kid,kAXValueAttribute as String).flatMap { raw -> Double? in
            CFGetTypeID(raw)==CFNumberGetTypeID() ? (raw as? NSNumber)?.doubleValue : nil
        }
        let enabled=attr(kid,kAXEnabledAttribute as String).flatMap { raw -> Bool? in
            CFGetTypeID(raw)==CFBooleanGetTypeID() ? (raw as? Bool) : nil
        }
        return ScopedScrollBarRead(node:kid,owned:owned(kid),
                                   parentIsArea:node(attr(kid,kAXParentAttribute as String)).map { CFEqual($0,area) } ?? false,
                                   orientation:attr(kid,kAXOrientationAttribute as String) as? String,
                                   enabled:enabled,settable:writable,value:value)
    })
    guard let bar=found,
          (try? documentValidateElement(bar,window:window)) != nil else { return nil }
    // A scroll bar named directly must be that bar, not the area's other one.
    if role(element)=="AXScrollBar" && !CFEqual(element,bar) { return nil }
    return bar
}

/// act()'s recheck for a window-scoped native scroll, after the preflight's
/// window listing and right before the scroll branch: the same process
/// instance, the pinned window listed exactly once, no sheet or modal, the
/// element still in it, and the bar proved again. `proved` gets that bar, the
/// only one windowScopeNativeScrollWrite may write.
func windowScopeNativeScrollRecheck(_ element:AXUIElement,_ action:[String:Any],_ scope:ParallelWindowScope,
                                    proved:inout AXUIElement?) -> String? {
    proved=nil
    guard WindowScopedNativeScroll.parametersAllowed(action) else { return "window_scope_requires_app" }
    guard nativeProcessStartIdentity(scope.pid)==scope.start else { return "window_scope_changed" }
    var diagnostic=WindowListingDiagnostic()
    let windows=realWindows(of:AXUIElementCreateApplication(scope.pid),diagnostic:&diagnostic)
    let matches=windows.filter { nativeWindowID($0)==scope.id }
    guard diagnostic.status=="ok",matches.count==1,CFEqual(matches[0],scope.window) else { return "window_scope_lost" }
    if windows.contains(where: {
        (attr($0,kAXModalAttribute as String) as? Bool)==true ||
        !(attr($0,"AXSheets") as? [AXUIElement] ?? []).isEmpty
    }) { return "window_scope_requires_app" }
    guard (try? documentValidateElement(element,window:scope.window)) != nil else { return "window_scope_changed" }
    guard let bar=windowScopeNativeScrollBar(element,window:scope.window,pid:scope.pid) else {
        return windowScopeScrollStop() ?? "window_scope_requires_app"
    }
    proved=bar
    return nil
}

/// act()'s single write for a window-scoped native scroll. It writes only the
/// bar the recheck proved, never a bar found by the legacy `scrollBar(near:)`
/// search or any other lookup. Just before the write: the same process
/// instance, the element still in the pinned window, and the bar proved again
/// and equal to `bar`; anything else refuses with nothing sent.
func windowScopeNativeScrollWrite(_ obsID:String,_ element:AXUIElement,_ action:[String:Any],
                                  _ scope:ParallelWindowScope,bar:AXUIElement) -> [String:Any] {
    guard WindowScopedNativeScroll.parametersAllowed(action),
          let direction=(action["direction"] ?? "down") as? String,direction=="up" || direction=="down",
          let pages=(action["pages"] ?? NSNumber(value:1)) as? NSNumber else { return parallelRefusal("window_scope_requires_app") }
    if abortState.isStopped {
        return ["type":"error","error":"aborted_by_user","effect":"not_started","detail":"사용자가 중단했습니다"]
    }
    guard nativeProcessStartIdentity(scope.pid)==scope.start,
          (try? documentValidateElement(element,window:scope.window)) != nil,
          WindowScopedNativeScroll.sameBar(proved:bar,
                                           again:windowScopeNativeScrollBar(element,window:scope.window,pid:scope.pid),
                                           same:{ CFEqual($0,$1) }) else { return parallelRefusal(windowScopeScrollStop() ?? "window_scope_changed") }
    guard let raw=attr(bar,kAXValueAttribute as String),CFGetTypeID(raw)==CFNumberGetTypeID(),
          let current=(raw as? NSNumber)?.doubleValue,current.isFinite,current>=0,current<=1 else {
        return parallelRefusal(windowScopeScrollStop() ?? "window_scope_changed")
    }
    let step=0.1*pages.doubleValue*(direction=="up" ? -1:1)
    let wanted=min(1.0,max(0.0,current+step))
    // Last guard, after every AX read and right before the only write: stop
    // or a gone caller (the bar proof above may have ended on either) sends
    // nothing.
    if let stop=windowScopeScrollStop() { return parallelRefusal(stop) }
    let scrolled=AXUIElementSetAttributeValue(bar,kAXValueAttribute as CFString,wanted as CFTypeRef)
    guard scrolled == .success else {
        // A setter can take effect before its reply times out.
        return ["type":"error","error":"action_failed","effect":"unknown",
                "detail":"스크롤에 실패했습니다 (\(scrolled.rawValue))"]
    }
    return ["type":"acted","action":"scroll","obs_id":obsID,"note":"not verified — observe again"]
}

final class ParallelSession {
    private var targets=HaejoScopeLease()
    private var scope:ParallelWindowScope?
    private var unscoped=false
    private var foreground:HaejoScopeLease?
    private var foregroundTarget:String?
    private var front:FrontClaim?
    private func beginForeground(_ target:String,deadline:Double?,cancelled:()->Bool) -> [String:Any] {
        while foreground==nil {
            let lease=HaejoScopeLease()
            guard waitForResource(lease,"global-input",deadline:deadline,cancelled:cancelled)
            else { return cancelled() ? parallelRefusal(abortState.isStopped ? "aborted_by_user" : "client_disconnected") : busyRefusal("input_busy","global-input") }
            if let task=targets.task {
                // The front token. While another task has it, the input lease
                // goes back between tries so that task can keep working.
                front=FrontClaim(task:task,deadline:nil)
                if front==nil {
                    if cancelled() { return parallelRefusal(abortState.isStopped ? "aborted_by_user" : "client_disconnected") }
                    if ProcessInfo.processInfo.systemUptime >= (deadline ?? 0) { return busyRefusal("input_busy",HaejoScopeLease.frontScope) }
                    usleep(20_000);continue
                }
            }
            foreground=lease;foregroundTarget=target
            ParallelWindowState.shared.foregroundOwned=true
        }
        return ["type":"foreground_lease","acquired":true]
    }
    func respond(_ request:[String:Any],connection:Int32) -> [String:Any] {
        // Task identity rides on a request; nothing past this point sees it.
        var msg=request
        let task=(msg.removeValue(forKey:"task_id") as? String).flatMap { HaejoScopeLease.isTask($0) ? $0 : nil }
        msg.removeValue(forKey:"invocation_id")
        // How long this request may stay in line for its app, window and input.
        let leaseWait=leaseWaitSeconds(msg.removeValue(forKey:"lease_wait_seconds"))
        if msg["type"] as? String=="task_release" {
            guard let task,Set(msg.keys)==Set(["type"]) else { return parallelRefusal("invalid_task_release") }
            return releaseTaskFront(task)
        }
        targets.task=task;targets.acting=actingRequest(msg)
        ParallelWindowState.shared.requestTask=task
        defer { ParallelWindowState.shared.requestTask=nil }
        if msg["type"] as? String=="release_targets" {
            guard Set(msg.keys)==Set(["type"]) else {return parallelRefusal("invalid_release_targets")}
            // A coordinator may prepare an app, yield it to another connection,
            // then return for a fresh observation without losing document pins.
            targets=HaejoScopeLease()
            foreground=nil;foregroundTarget=nil;front=nil;scope=nil;unscoped=false
            ParallelWindowState.shared.foregroundOwned=false
            ParallelWindowState.shared.current=nil
            latestObsID="";latestElements=[];latestProcessStart=nil
            latestTargetPID = -1;latestTargetName="";latestDocumentToken=nil
            pendingSelect=nil;spentMenu=nil;savePanelTokens.removeAll()
            return ["type":"targets_released","observation_invalidated":true]
        }
        if msg["type"] as? String=="foreground_end" {
            guard foregroundTarget==msg["target"] as? String else { return parallelRefusal("foreground_scope_changed") }
            ParallelWindowState.shared.foregroundOwned=false
            front?.raised(bundle:foregroundTarget ?? "")
            foreground=nil;foregroundTarget=nil;front=nil
            return ["type":"foreground_lease","acquired":false]
        }
        if msg["type"] as? String=="window_list" { return handle(msg) }
        guard let target=msg["target"] as? String else { return handle(msg) }
        let began=ProcessInfo.processInfo.systemUptime
        let deadline=min(msg["click_deadline_uptime"] as? Double ?? .infinity,began+leaseWait)
        ParallelWindowState.shared.requestDeadline=deadline
        defer { ParallelWindowState.shared.requestDeadline=nil }
        if targets.holderPID == 0 {
            var peer: pid_t = 0
            var size = socklen_t(MemoryLayout<pid_t>.size)
            if getsockopt(connection, SOL_LOCAL, LOCAL_PEERPID, &peer, &size) == 0 { targets.holderPID = peer }
        }
        func disconnected() -> Bool {
            var channel=pollfd(fd:connection,events:0,revents:0)
            _ = poll(&channel,1,0)
            if channel.revents & Int16(POLLHUP|POLLERR|POLLNVAL) != 0 { return true }
            var byte:UInt8=0
            return recv(connection,&byte,1,MSG_PEEK|MSG_DONTWAIT)==0
        }
        func cancelled() -> Bool { abortState.isStopped || disconnected() }
        // A closed client is not a person pressing stop (2026-11-05: four
        // "aborted_by_user" with nobody touching anything).
        func stopCode() -> String { abortState.isStopped ? "aborted_by_user" : "client_disconnected" }
        if scope != nil && msg["window_scope_id"] == nil { return parallelRefusal("window_scope_changed") }
        let appShared=msg["window_scope_id"] != nil
        // Taking the whole app: another task's claim on one of its windows
        // stands as a claim on the app (WindowClaims).
        targets.partClaim=appShared ? nil : { WindowClaims.foreign(bundle:target,task:task)?.claim }
        func busy(_ scope: String) -> [String:Any] {
            busyRefusal("target_busy",(appShared ? nil : WindowClaims.foreign(bundle:target,task:task)?.scope) ?? scope)
        }
        if !waitForResource(targets,"app-id:"+target.lowercased(),shared:appShared,
                            deadline:deadline,cancelled:cancelled) {
            return cancelled() ? parallelRefusal(stopCode()) : busy("app-id:"+target.lowercased())
        }
        guard let pid=pid(forBundle:target) else {
            if msg["type"] as? String=="foreground_begin" { return beginForeground(target,deadline:deadline,cancelled:cancelled) }
            return handle(msg)
        }
        if let number=msg["window_scope_id"] as? NSNumber {
            guard !unscoped,CFGetTypeID(number) != CFBooleanGetTypeID(),
                  number.doubleValue.isFinite,number.doubleValue==Double(number.uint32Value),number.uint32Value>0,
                  let start=nativeProcessStartIdentity(pid) else { return parallelRefusal("window_scope_changed") }
            let id=number.uint32Value
            if let fixed=scope {
                guard fixed.pid==pid,fixed.id==id,fixed.start==start else { return parallelRefusal("window_scope_changed") }
            } else {
                guard ["observe","tab_select"].contains(msg["type"] as? String ?? "") else { return parallelRefusal("window_scope_requires_observation") }
            }
            let windowScope=WindowClaims.scope(pid,start,id)
            guard waitForResource(targets,"app:\(pid)",shared:true,deadline:deadline,cancelled:cancelled),
                  waitForResource(targets,windowScope,deadline:deadline,cancelled:cancelled)
            else {
                if cancelled() { return parallelRefusal(stopCode()) }
                // Name the task whose claim is on this window, when that is what was in the way.
                return busy(HaejoScopeLease.holder(windowScope)?["holder_task"] != nil ? windowScope : "app:\(pid)")
            }
            var listing=WindowListingDiagnostic()
            let matches=realWindows(of:AXUIElementCreateApplication(pid),diagnostic:&listing).filter { nativeWindowID($0)==id }
            if appControlRefused(listing) { return parallelRefusal("app_control_not_allowed") }
            guard listing.status=="ok",matches.count==1 else {
                var refusal=parallelRefusal("window_scope_lost")
                refusal["reason"]=windowAbsenceReason(pid,id)
                return refusal
            }
            if let previous=scope,!CFEqual(previous.window,matches[0]) { return parallelRefusal("window_scope_changed") }
            let fixed=scope ?? ParallelWindowScope(pid:pid,id:id,start:start,window:matches[0])
            scope=fixed;ParallelWindowState.shared.current=fixed
            if let task { WindowClaims.list(pid,start,id,task:task) }
            if let problem=windowScopeActionProblem(msg,fixed) { return parallelRefusal(problem) }
        } else {
            guard scope==nil else { return parallelRefusal("window_scope_changed") }
            guard waitForResource(targets,"app:\(pid)",deadline:deadline,cancelled:cancelled)
            else { return cancelled() ? parallelRefusal(stopCode()) : busy("app:\(pid)") }
            unscoped=true
        }
        // Working in the app this task raised keeps its hold on the front.
        if let task {
            HaejoScopeLease.renew(HaejoScopeLease.frontScope,task:task) { $0["raised"] as? Int==Int(pid) }
        }
        if msg["type"] as? String=="foreground_begin" {
            return beginForeground(target,deadline:deadline,cancelled:cancelled)
        }
        if cancelled() { return parallelRefusal(stopCode()) }
        // A native approval card waits inside handle(); it ends when this
        // request's caller goes away or stop is pressed.
        NativeApproval.callerGone=cancelled
        defer { NativeApproval.callerGone={ false } }
        var reply=handle(msg)
        let ms=Int((ProcessInfo.processInfo.systemUptime-began)*1000)
        if ms>20 { reply["coordination_elapsed_ms"]=ms }
        return reply
    }
}

// Metadata only: discovery must not need an exclusive app lease while another
// agent is already working in one of its windows. Every later action repins.
func parallelWindowList(_ target:String) -> [String:Any] {
    guard let pid=pid(forBundle:target),let start=nativeProcessStartIdentity(pid) else {
        return parallelRefusal("target_not_found")
    }
    var diagnostic=WindowListingDiagnostic()
    let windows=realWindows(of:AXUIElementCreateApplication(pid),diagnostic:&diagnostic)
    guard ["ok","no_value"].contains(diagnostic.status) else {
        return parallelRefusal(appControlRefused(diagnostic) ? "app_control_not_allowed" : "window_list_unavailable")
    }
    let server=serverWindows(pid)
    var listed=Set<UInt32>()
    let rows=windows.prefix(128).compactMap { window -> [String:Any]? in
        guard let id=nativeWindowID(window) else { return nil }
        listed.insert(id)
        var row:[String:Any]=["window_id":Int(id),"title":String((str(window,kAXTitleAttribute as String) ?? "").prefix(200))]
        if let url=windowPageURL(window) { row["url"]=url }
        if let onScreen=server[id] { row["on_screen"]=onScreen }
        // The open task working in this window, so a planner picks another one.
        if let claim=HaejoScopeLease.liveClaim(HaejoScopeLease.note(WindowClaims.scope(pid,start,id))) { row["claimed_by"]=claim.task }
        let tabs=browserTabRows(window,url:row["url"] as? String,title:row["title"] as? String ?? "")
        if !tabs.isEmpty { row["tabs"]=tabs }
        return row
    }
    guard nativeProcessStartIdentity(pid)==start else { return parallelRefusal("target_changed") }
    var reply:[String:Any]=["type":"windows","target":target,"pid":Int(pid),"process_start":start,"windows":rows,
                            "screen":screenState()]
    // Accessibility lists only what the app hands it. The window server also
    // knows windows on other Spaces; a window it has and accessibility omits
    // was seen missing for 30 s+ while `--window-id` still reached it
    // (Safari popup player, june-mba 2026-11-09), and read as "closed".
    let unlisted=server.filter { !listed.contains($0.key) }.sorted { $0.key < $1.key }.prefix(64).map { id,onScreen in
        ["window_id":Int(id),"reason":onScreen ? "enumeration_partial" : "not_on_active_space"] as [String:Any]
    }
    if !unlisted.isEmpty { reply["unlisted"]=Array(unlisted) }
    if rows.isEmpty, let reason=emptyListingReason(reply["screen"] as! [String:Any], unlisted:!unlisted.isEmpty) {
        reply["reason"]=reason
    }
    return reply
}

/// Layer-0 windows the window server has for this process: id -> on screen now.
/// Needs no screen-recording permission (ids and flags only, no titles).
func serverWindows(_ pid:pid_t) -> [UInt32:Bool] {
    guard let entries=CGWindowListCopyWindowInfo([.optionAll,.excludeDesktopElements],kCGNullWindowID) as? [[String:Any]] else { return [:] }
    // Browsers keep untitled internal surfaces at layer 0 (Safari: four
    // menu-bar-high strips, 18x20 badges, a 171x60 piece on screen;
    // jiun-MBP 2026-11-10). A real window has a title in the window server
    // when names are readable at all, and a window-sized frame otherwise.
    var rows:[(UInt32,Bool,String,CGRect)]=[]
    for entry in entries {
        guard (entry[kCGWindowOwnerPID as String] as? Int).map({ pid_t($0) })==pid,
              (entry[kCGWindowLayer as String] as? Int)==0,
              let number=entry[kCGWindowNumber as String] as? NSNumber,
              let bounds=entry[kCGWindowBounds as String] as? [String:Any],
              let rect=CGRect(dictionaryRepresentation:bounds as CFDictionary) else { continue }
        rows.append((number.uint32Value,(entry[kCGWindowIsOnscreen as String] as? Bool) ?? false,
                     entry[kCGWindowName as String] as? String ?? "",rect))
    }
    let namesReadable=rows.contains { !$0.2.isEmpty }
    var found:[UInt32:Bool]=[:]
    for (id,onScreen,name,rect) in rows {
        // Without screen recording no window has a name; a 215x131 untitled
        // Safari surface then passed a 160x120 floor (rc.38, 2026-11-10).
        if namesReadable ? name.isEmpty : (rect.width<320 || rect.height<200) { continue }
        found[id]=onScreen
    }
    return found
}

func screenState() -> [String:Any] {
    var state:[String:Any]=["display_asleep":CGDisplayIsAsleep(CGMainDisplayID()) != 0]
    if let session=CGSessionCopyCurrentDictionary() as? [String:Any] {
        state["locked"]=session["CGSSessionScreenIsLocked"] as? Bool == true
        state["on_console"]=session[kCGSessionOnConsoleKey as String] as? Bool ?? false
    }
    return state
}

func emptyListingReason(_ screen:[String:Any], unlisted:Bool) -> String? {
    if screen["locked"] as? Bool == true { return "screen_locked" }
    if screen["on_console"] as? Bool == false { return "session_not_on_console" }
    if screen["display_asleep"] as? Bool == true { return "display_asleep" }
    return unlisted ? "windows_not_listed" : nil
}

/// Why a window id this connection pinned cannot be found now.
func windowAbsenceReason(_ pid:pid_t,_ id:UInt32) -> String {
    let screen=screenState()
    if screen["locked"] as? Bool == true { return "screen_locked" }
    if screen["on_console"] as? Bool == false { return "session_not_on_console" }
    if screen["display_asleep"] as? Bool == true { return "display_asleep" }
    guard let onScreen=serverWindows(pid)[id] else { return "window_closed" }
    return onScreen ? "enumeration_partial" : "not_on_active_space"
}

/// The page a browser window shows, as origin + path (no query or fragment:
/// those can carry session tokens). A bounded breadth-first look for the
/// first AXWebArea; nil for non-web windows.
///
/// While a page shows a JavaScript alert, Safari replaces its web area with
/// the dialog and every window of that web process stops answering for page
/// content — exactly when a "lesson finished" popup must be found. The
/// address field still carries the full URL in AXHelp, so it is the fallback.
func windowPageURL(_ window:AXUIElement) -> String? {
    func cleaned(_ raw:String?) -> String? {
        guard let raw,raw.count<=4096,var parts=URLComponents(string:raw),
              let scheme=parts.scheme?.lowercased(),["http","https","file"].contains(scheme) else { return nil }
        parts.query=nil;parts.fragment=nil;parts.user=nil;parts.password=nil
        return parts.string.map { String($0.prefix(512)) }
    }
    var addressURL:String?=nil
    var queue:[(AXUIElement,Int)]=[(window,0)]
    var visited=0
    // Listing must stay cheap even when the app answers slowly.
    let deadline=ProcessInfo.processInfo.systemUptime+0.4
    while !queue.isEmpty && visited<400 && ProcessInfo.processInfo.systemUptime<deadline {
        let (node,depth)=queue.removeFirst();visited+=1
        _ = AXUIElementSetMessagingTimeout(node,0.25)
        if str(node,kAXRoleAttribute as String)=="AXWebArea" {
            if let url=cleaned((attr(node,"AXURL") as? URL)?.absoluteString ?? str(node,"AXURL")) { return url }
        }
        if addressURL==nil, depth<=4,
           str(node,kAXIdentifierAttribute as String)?.hasPrefix("WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD")==true {
            // The address field shows the full URL in AXHelp while it is a
            // static label, and only host+path in AXValue as a text field
            // (no scheme; the window identifier says IsSecure=true|false).
            if let full=cleaned(str(node,kAXHelpAttribute as String)) {
                addressURL=full
            } else if let shown=str(node,kAXValueAttribute as String), !shown.isEmpty, !shown.contains(" ") {
                let secure=str(window,kAXIdentifierAttribute as String)?.contains("IsSecure=true")==true
                addressURL=cleaned(shown.contains("://") ? shown : (secure ? "https://" : "http://")+shown)
            }
        }
        guard depth<12,let children=attr(node,kAXChildrenAttribute as String) as? [AXUIElement] else { continue }
        for child in children.prefix(64) { queue.append((child,depth+1)) }
    }
    return addressURL
}

// MARK: - Browser tabs

struct BrowserTab {
    let element:AXUIElement
    let title:String
    let selected:Bool
    let pinned:Bool
}

/// The tabs of a browser window, in tab-bar order. Safari 27.2 lists them as
/// AXRadioButton (subrole AXTabButton) children of a group identified
/// "TabBar?isSeparate=…"; each carries AXTitle, AXValue 1 when selected, an
/// identifier "TabBarTab?…isPinned=…&isActive=…", AXPress, and no address.
/// Empty when the window shows no tab bar (one tab, or not a browser).
func browserTabs(_ window:AXUIElement) -> [BrowserTab] {
    var queue:[(AXUIElement,Int)]=[(window,0)]
    var visited=0
    let deadline=ProcessInfo.processInfo.systemUptime+0.4
    while !queue.isEmpty && visited<300 && ProcessInfo.processInfo.systemUptime<deadline {
        let (node,depth)=queue.removeFirst();visited+=1
        _ = AXUIElementSetMessagingTimeout(node,0.25)
        let role=str(node,kAXRoleAttribute as String) ?? ""
        if role=="AXWebArea" { continue }
        guard let children=attr(node,kAXChildrenAttribute as String) as? [AXUIElement] else { continue }
        if str(node,kAXIdentifierAttribute as String)?.hasPrefix("TabBar?")==true {
            let tabs=children.prefix(512).compactMap { child -> BrowserTab? in
                let id=str(child,kAXIdentifierAttribute as String) ?? ""
                guard str(child,kAXRoleAttribute as String)=="AXRadioButton",id.hasPrefix("TabBarTab") else { return nil }
                let title=str(child,kAXTitleAttribute as String) ?? str(child,kAXDescriptionAttribute as String) ?? ""
                let selected=id.contains("isActive=") ? id.contains("isActive=true")
                    : (attr(child,kAXValueAttribute as String) as? NSNumber)?.boolValue==true
                return BrowserTab(element:child,title:String(title.prefix(200)),selected:selected,
                                  pinned:id.contains("isPinned=true"))
            }
            if !tabs.isEmpty { return tabs }
        }
        guard depth<5 else { continue }
        for child in children.prefix(64) { queue.append((child,depth+1)) }
    }
    return []
}

/// Listing rows: `index`, `title`, `selected`, `pinned` when set, and `url`
/// for the selected tab (the only page whose web area exists; Safari gives a
/// background tab a title and no address). A browser window that shows no tab
/// bar has one tab: its page.
func browserTabRows(_ window:AXUIElement,url:String?,title:String) -> [[String:Any]] {
    let tabs=browserTabs(window)
    if tabs.isEmpty {
        guard let url else { return [] }
        return [["index":0,"title":title,"selected":true,"url":url]]
    }
    return tabs.prefix(256).enumerated().map { index,tab in
        // A tab opened in the background keeps a title made from its address
        // on its button even after its page loaded (Safari 27.2); the window
        // title is the page title of the tab that is showing.
        var row:[String:Any]=["index":index,"title":tab.selected && !title.isEmpty ? title : tab.title,"selected":tab.selected]
        if tab.pinned { row["pinned"]=true }
        if tab.selected, let url { row["url"]=url }
        return row
    }
}

let browserTabRoutes=["ax_press","window_pointer","front_pointer"]

/// Select one tab of the window this connection is pinned to, and say how.
/// Routes in order: AXPress on the tab button (background); a click bound to
/// the window, posted to the process (background); the real pointer with the
/// browser in front, the previous front app restored afterwards. Each route
/// is checked by the tab reporting selected; the reply carries the page the
/// window shows then.
func parallelTabSelect(_ request:[String:Any]) -> [String:Any] {
    guard Set(request.keys)==Set(["type","target","window_scope_id","tab"]),
          let msg=request["tab"] as? [String:Any],Set(msg.keys).isSubset(of:["index","title","route"]),
          let scope=ParallelWindowState.shared.current,
          let number=msg["index"] as? NSNumber,CFGetTypeID(number) != CFBooleanGetTypeID(),
          number.doubleValue==Double(number.intValue),number.intValue>=0,
          msg["title"] == nil || msg["title"] is String,
          msg["route"] == nil || browserTabRoutes.contains(msg["route"] as? String ?? "") else {
        return parallelRefusal("invalid_tab_select")
    }
    let window=scope.window,pid=scope.pid,index=number.intValue
    let before=windowPageURL(window)
    func page(_ route:String,_ extra:[String:Any]=[:]) -> [String:Any] {
        // The newly shown tab's web area can take a moment to replace the
        // previous one (two tabs on one address settle at the time limit).
        var url=windowPageURL(window)
        let until=ProcessInfo.processInfo.systemUptime+1.5
        while (url==nil || (route != "already_selected" && url==before)) && ProcessInfo.processInfo.systemUptime<until {
            usleep(100_000);url=windowPageURL(window)
        }
        let tabs=browserTabs(window)
        let shown=String((str(window,kAXTitleAttribute as String) ?? "").prefix(200))
        var reply:[String:Any]=["type":"tab_selected","window_id":Int(scope.id),"index":index,"route":route,
            "title":shown.isEmpty && tabs.indices.contains(index) ? tabs[index].title : shown]
        if let url { reply["url"]=url }
        return reply.merging(extra) { current,_ in current }
    }
    let tabs=browserTabs(window)
    if tabs.isEmpty {
        guard index==0,windowPageURL(window) != nil else { return parallelRefusal("tab_not_found") }
        return page("already_selected")
    }
    let windowTitle=String((str(window,kAXTitleAttribute as String) ?? "").prefix(200))
    guard tabs.indices.contains(index),
          (msg["title"] as? String).map({ $0==tabs[index].title || (tabs[index].selected && $0==windowTitle) }) ?? true else {
        var refusal=parallelRefusal("tab_changed")
        refusal["tabs"]=browserTabRows(window,url:windowPageURL(window),title:windowTitle)
        return refusal
    }
    if tabs[index].selected { return page("already_selected") }
    let tab=tabs[index].element
    func selected(within seconds:Double) -> Bool {
        let until=ProcessInfo.processInfo.systemUptime+seconds
        while true {
            let now=browserTabs(window)
            if now.indices.contains(index),now[index].selected { return true }
            if ProcessInfo.processInfo.systemUptime>=until || abortState.isStopped { return false }
            usleep(50_000)
        }
    }
    func described(_ error:Error) -> String {
        switch error {
        case NativeWindowInputError.refused(let text),NativeWindowInputError.unavailable(let text),
             NativeWindowInputError.needsForeground(let text): return text
        default: return "failed"
        }
    }
    func pointerFree(_ lease:HaejoScopeLease) -> String? {
        guard waitForResource(lease,"global-input",deadline:ProcessInfo.processInfo.systemUptime+5) else { return "input_busy" }
        return CGEventSource.buttonState(.combinedSessionState,button:.left) ? "pointer_in_use" : nil
    }
    var attempts:[[String:Any]]=[]
    var extra:[String:Any]=[:]
    for route in (msg["route"] as? String).map({ [$0] }) ?? browserTabRoutes {
        if abortState.isStopped { return parallelRefusal("aborted_by_user") }
        var problem:String?
        switch route {
        case "ax_press":
            var names:CFArray?
            if AXUIElementCopyActionNames(tab,&names) != .success || !(names as? [String] ?? []).contains(kAXPressAction as String) {
                problem="no_press_action"
            } else {
                let error=AXUIElementPerformAction(tab,kAXPressAction as CFString)
                // -25204 can report a press that did happen; the check decides.
                if error != .success && error.rawValue != -25204 { problem="press_failed_\(error.rawValue)" }
            }
        case "window_pointer":
            let lease=HaejoScopeLease()
            problem=pointerFree(lease)
            if problem==nil {
                _ = AXUIElementPerformAction(tab,"AXScrollToVisible" as CFString)
                do {
                    let click=try buildNativeWindowClick(captureNativeWindowBinding(tab,pid,expectedStart:scope.start))
                    try nativePIDPost(click.down,pid);usleep(40_000);try nativePIDPost(click.up,pid)
                    withExtendedLifetime(click.owners) {}
                } catch { problem=described(error) }
            }
            withExtendedLifetime(lease) {}
        default:
            let lease=HaejoScopeLease()
            problem=pointerFree(lease)
            if problem==nil { problem=frontPointerPress(tab,window:window,pid:pid,windowID:scope.id,done:{ selected(within:2) },report:&extra) }
            withExtendedLifetime(lease) {}
        }
        if problem==nil,selected(within:2) {
            if !attempts.isEmpty { extra["attempts"]=attempts }
            return page(route,extra)
        }
        attempts.append(["route":route,"result":problem ?? "not_selected"])
    }
    // A press or click that went out and left the tab unselected may have
    // landed on something else; a route that never sent one did nothing.
    var refusal=parallelRefusal("tab_select_failed")
    refusal["effect"]=attempts.contains { $0["result"] as? String=="not_selected" } ? "unknown" : "not_started"
    refusal["attempts"]=attempts
    return refusal.merging(extra) { current,_ in current }
}

// MARK: - Live tab continuity (read-only, `--live-tab-watch`)
//
// One question, asked twice: is the person still looking at the same Safari
// tab and document they were looking at when the check began? The guard runs
// only inside an authenticated launcher connection (HaejoHelper.swift,
// serveLauncher) and answers with single bytes; nothing it reads leaves this
// process, is logged or is written anywhere.

// BEGIN LiveTabIdentity
// Pure and standard-library only, so a test can compile this section alone
// with synthetic nodes. `same` is the identity test for a node (CFEqual for
// AXUIElement in the helper).

/// The whole wire: one ASCII byte each way.
enum LiveTabByte {
    static let begin: UInt8 = 0x42        // 'B' launcher -> helper, before any probing
    static let ready: UInt8 = 0x52        // 'R' baseline captured
    static let check: UInt8 = 0x43        // 'C' launcher -> helper, one recheck
    static let same: UInt8 = 0x59         // 'Y'
    static let changed: UInt8 = 0x4E      // 'N'
    static let unverifiable: UInt8 = 0x55 // 'U'
}

enum LiveTabVerdict: Equatable {
    case same, changed, unverifiable
    var byte: UInt8 {
        switch self {
        case .same: return LiveTabByte.same
        case .changed: return LiveTabByte.changed
        case .unverifiable: return LiveTabByte.unverifiable
        }
    }
}

struct LiveTabRequest: Equatable {
    let bundle: String
    let pid: Int32
    let windowID: UInt32
}

/// A tab button as the scan saw it; `selected` nil when its state was not
/// stated. No title is ever part of this.
struct LiveTabButton<Node> {
    let node: Node
    let selected: Bool?
}

/// What one bounded walk of the window's chrome found. `complete` is false
/// when any budget ran out or any read failed: an incomplete walk proves
/// neither "one page" nor "no tab bar".
struct LiveTabScan<Node> {
    var complete: Bool
    var webAreas: [Node]
    var tabBars: [[LiveTabButton<Node>]]
}

enum LiveTabStrip<Node> {
    /// A complete walk found no tab bar: a true single page.
    case single
    case tabs(selected: Node, index: Int, count: Int)
}

struct LiveTabPage<Node> {
    let processStart: Double
    let windowID: UInt32
    let window: Node
    let webArea: Node
    /// Full document URL, fragment included; helper memory only.
    let url: String
    let strip: LiveTabStrip<Node>
}

enum LiveTabRead<Node> {
    case page(LiveTabPage<Node>)
    /// Provably not the original target any more (process ended or replaced,
    /// another app or window in front, window gone).
    case moved
    /// Could not be read well enough to say anything.
    case unreadable
}

enum LiveTabIdentity {
    static let flag = "--live-tab-watch"
    static let bundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]
    static let beginTimeout: Double = 3
    static let absoluteDeadline: Double = 100
    static let maxTabs = 256
    static let maxURLBytes = 8192

    /// `--live-tab-watch <bundle> <pid> <windowID>`, flag exactly once and
    /// last (exact suffix, nothing after the window id), canonical positive
    /// decimals only (no sign, no leading zero).
    static func parse(_ argv: [String]) -> LiveTabRequest? {
        guard argv.filter({ $0 == flag }).count == 1,
              let i = argv.firstIndex(of: flag), argv.count == i + 4,
              bundles.contains(argv[i + 1]),
              let pid = decimal(argv[i + 2], max: UInt64(Int32.max)),
              let window = decimal(argv[i + 3], max: UInt64(UInt32.max)) else { return nil }
        return LiveTabRequest(bundle: argv[i + 1], pid: Int32(pid), windowID: UInt32(window))
    }

    static func decimal(_ text: String, max: UInt64) -> UInt64? {
        let bytes = Array(text.utf8)
        guard !bytes.isEmpty, bytes.count <= 10, bytes[0] != 0x30,
              bytes.allSatisfy({ $0 >= 0x30 && $0 <= 0x39 }) else { return nil }
        var value: UInt64 = 0
        for b in bytes { value = value * 10 + UInt64(b - 0x30) }
        return value >= 1 && value <= max ? value : nil
    }

    /// A page address we can compare: http(s) or file, bounded, no whitespace
    /// or controls. Kept whole — fragments are not ignored.
    static func url(_ raw: String?) -> String? {
        guard let raw, !raw.isEmpty, raw.utf8.count <= maxURLBytes,
              !raw.unicodeScalars.contains(where: { $0.value <= 0x20 || $0.value == 0x7F }) else { return nil }
        let lower = raw.lowercased()
        guard ["http://", "https://", "file://"].contains(where: { lower.hasPrefix($0) && lower.count > $0.count })
        else { return nil }
        return raw
    }

    /// Exactly one tab bar with one, unambiguous selected tab; no tab bar at
    /// all only after a complete walk. Anything else is nil (unreadable).
    static func strip<Node>(_ bars: [[LiveTabButton<Node>]], complete: Bool,
                            same: (Node, Node) -> Bool) -> LiveTabStrip<Node>? {
        guard complete else { return nil }
        if bars.isEmpty { return .single }
        guard bars.count == 1, let bar = bars.first, !bar.isEmpty, bar.count <= maxTabs,
              bar.allSatisfy({ $0.selected != nil }) else { return nil }
        let chosen = bar.indices.filter { bar[$0].selected == true }
        guard chosen.count == 1 else { return nil }
        for a in bar.indices { for b in bar.indices where b > a { if same(bar[a].node, bar[b].node) { return nil } } }
        return .tabs(selected: bar[chosen[0]].node, index: chosen[0], count: bar.count)
    }

    /// Assemble one read from verified process/window facts plus a scan.
    /// Missing or ambiguous page facts make the read unreadable.
    static func read<Node>(processStart: Double?, windowID: UInt32, window: Node,
                           scan: LiveTabScan<Node>, rawURL: String?,
                           same: (Node, Node) -> Bool) -> LiveTabRead<Node> {
        guard let processStart, processStart.isFinite, processStart > 0, windowID != 0,
              scan.complete, scan.webAreas.count == 1,
              let address = url(rawURL),
              let tabs = strip(scan.tabBars, complete: scan.complete, same: same) else { return .unreadable }
        return .page(LiveTabPage(processStart: processStart, windowID: windowID, window: window,
                                 webArea: scan.webAreas[0], url: address, strip: tabs))
    }

    /// One read against the baseline.
    ///  - N: anything provably different (process, window, URL, selected tab,
    ///    tab position/count, tab bar appearing or disappearing).
    ///  - Y: everything equal AND the same web-area identity.
    ///  - U: unreadable, or equal facts with a different web area (a reload,
    ///    or a single page whose identity cannot be confirmed).
    static func compare<Node>(_ base: LiveTabPage<Node>, _ now: LiveTabRead<Node>,
                              same: (Node, Node) -> Bool) -> LiveTabVerdict {
        let page: LiveTabPage<Node>
        switch now {
        case .unreadable: return .unverifiable
        case .moved: return .changed
        case .page(let p): page = p
        }
        guard page.processStart == base.processStart, page.windowID == base.windowID,
              same(page.window, base.window), page.url == base.url else { return .changed }
        switch (base.strip, page.strip) {
        case (.single, .single):
            break
        case let (.tabs(s0, i0, c0), .tabs(s1, i1, c1)):
            guard same(s0, s1), i0 == i1, c0 == c1 else { return .changed }
        default:
            return .changed
        }
        return same(page.webArea, base.webArea) ? .same : .unverifiable
    }

    /// Two consecutive reads that agree completely, or no baseline.
    static func baseline<Node>(_ first: LiveTabRead<Node>, _ second: LiveTabRead<Node>,
                               same: (Node, Node) -> Bool) -> LiveTabPage<Node>? {
        guard case .page(let page) = first, compare(page, second, same: same) == .same else { return nil }
        return page
    }

    /// The one recheck: two reads, each held to the baseline. Any provable
    /// change wins; Y only when both reads say Y.
    static func verdict<Node>(_ base: LiveTabPage<Node>, _ first: LiveTabRead<Node>,
                              _ second: LiveTabRead<Node>, same: (Node, Node) -> Bool) -> LiveTabVerdict {
        let a = compare(base, first, same: same), b = compare(base, second, same: same)
        if a == .changed || b == .changed { return .changed }
        return a == .same && b == .same ? .same : .unverifiable
    }
}
// END LiveTabIdentity

/// Bounded, read-only reads of the target window for the tab guard. Reads
/// no titles, descriptions or text values; never descends into page content.
struct LiveTabProbe {
    let request: LiveTabRequest
    static let readBudget: Double = 1.5
    static let maxNodes = 800
    static let maxDepth = 16
    static let maxChildren = 256
    static let maxWebAreas = 4

    private static func now() -> Double { ProcessInfo.processInfo.systemUptime }

    private static func copy(_ node: AXUIElement, _ name: String, until: Double) -> (AXError, CFTypeRef?) {
        let left = until - now()
        guard left > 0 else { return (.cannotComplete, nil) }
        _ = AXUIElementSetMessagingTimeout(node, Float(min(0.25, left)))
        var value: CFTypeRef?
        let error = AXUIElementCopyAttributeValue(node, name as CFString, &value)
        return (error, value)
    }

    /// ok=true with nil means "has none"; ok=false means a failed read.
    private static func text(_ node: AXUIElement, _ name: String, until: Double) -> (ok: Bool, value: String?) {
        let (error, value) = copy(node, name, until: until)
        switch error {
        case .success:
            guard let value else { return (true, nil) }
            guard CFGetTypeID(value) == CFStringGetTypeID() else { return (false, nil) }
            return (true, value as? String)
        case .noValue, .attributeUnsupported: return (true, nil)
        default: return (false, nil)
        }
    }

    private static func children(_ node: AXUIElement, until: Double) -> [AXUIElement]? {
        let (error, value) = copy(node, kAXChildrenAttribute as String, until: until)
        switch error {
        case .success:
            guard let value else { return [] }
            guard CFGetTypeID(value) == CFArrayGetTypeID(), let list = value as? [AnyObject],
                  list.count <= maxChildren,
                  list.allSatisfy({ CFGetTypeID($0) == AXUIElementGetTypeID() }) else { return nil }
            return list.map { $0 as! AXUIElement }
        case .noValue, .attributeUnsupported: return []
        default: return nil
        }
    }

    /// Breadth-first over the window's chrome. Web areas are collected, not
    /// entered; a "TabBar?" group yields its direct tab buttons, whose state
    /// comes from the identifier only (no title, no value).
    static func scan(_ window: AXUIElement, until: Double) -> LiveTabScan<AXUIElement> {
        var result = LiveTabScan<AXUIElement>(complete: false, webAreas: [], tabBars: [])
        var queue: [(AXUIElement, Int)] = [(window, 0)]
        var head = 0
        while head < queue.count {
            guard now() < until, head < maxNodes else { return result }
            let (node, depth) = queue[head]; head += 1
            let role = text(node, kAXRoleAttribute as String, until: until)
            guard role.ok else { return result }
            if role.value == "AXWebArea" {
                result.webAreas.append(node)
                if result.webAreas.count > maxWebAreas { return result }
                continue
            }
            let identifier = text(node, kAXIdentifierAttribute as String, until: until)
            guard identifier.ok, let kids = children(node, until: until) else { return result }
            if identifier.value?.hasPrefix("TabBar?") == true {
                var buttons: [LiveTabButton<AXUIElement>] = []
                for kid in kids {
                    let kidRole = text(kid, kAXRoleAttribute as String, until: until)
                    let kidID = text(kid, kAXIdentifierAttribute as String, until: until)
                    guard kidRole.ok, kidID.ok else { return result }
                    guard kidRole.value == "AXRadioButton", let id = kidID.value, id.hasPrefix("TabBarTab") else { continue }
                    let selected: Bool? = id.contains("isActive=true") ? true : (id.contains("isActive=false") ? false : nil)
                    buttons.append(LiveTabButton(node: kid, selected: selected))
                }
                result.tabBars.append(buttons)
                continue
            }
            if kids.isEmpty { continue }
            guard depth < maxDepth, queue.count + kids.count <= maxNodes * 4 else { return result }
            for kid in kids { queue.append((kid, depth + 1)) }
        }
        result.complete = true
        return result
    }

    private enum ServerWindow { case ok, gone, unknown }

    /// The window server still has this id as the target's on-screen
    /// layer-0 window (ids and flags only).
    private func serverWindow() -> ServerWindow {
        guard let entries = CGWindowListCopyWindowInfo([.optionIncludingWindow], request.windowID)
                as? [[String: Any]] else { return .unknown }
        guard let entry = entries.first(where: {
            ($0[kCGWindowNumber as String] as? NSNumber)?.uint32Value == request.windowID
        }) else { return .gone }
        guard (entry[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == request.pid,
              (entry[kCGWindowLayer as String] as? NSNumber)?.intValue == 0,
              (entry[kCGWindowIsOnscreen as String] as? Bool) == true else { return .gone }
        return .ok
    }

    /// nil when the target is the regular frontmost app with the exact bundle.
    private func front() -> LiveTabRead<AXUIElement>? {
        guard let app = NSRunningApplication(processIdentifier: request.pid), !app.isTerminated else { return .moved }
        guard app.bundleIdentifier == request.bundle, app.activationPolicy == .regular else { return .moved }
        guard let pid = nativeFrontmostProcessPID() else { return .unreadable }
        return pid == request.pid ? nil : .moved
    }

    func read() -> LiveTabRead<AXUIElement> {
        let until = Self.now() + Self.readBudget
        let pid = request.pid
        guard let start = nativeProcessStartIdentity(pid) else {
            return nativeProcessInstanceEnded(pid, expectedStart: nil) ? .moved : .unreadable
        }
        if let early = front() { return early }
        switch serverWindow() {
        case .ok: break
        case .gone: return .moved
        case .unknown: return .unreadable
        }
        let app = AXUIElementCreateApplication(pid)
        let (error, raw) = Self.copy(app, kAXFocusedWindowAttribute as String, until: until)
        guard error == .success, let raw, CFGetTypeID(raw) == AXUIElementGetTypeID() else { return .unreadable }
        let window = raw as! AXUIElement
        guard Self.text(window, kAXRoleAttribute as String, until: until).value == kAXWindowRole as String
        else { return .unreadable }
        _ = AXUIElementSetMessagingTimeout(window, Float(max(0.01, min(0.25, until - Self.now()))))
        guard let id = nativeWindowID(window) else { return .unreadable }
        guard id == request.windowID else { return .moved }
        let scan = Self.scan(window, until: until)
        var rawURL: String?
        if scan.complete, scan.webAreas.count == 1 {
            let (urlError, value) = Self.copy(scan.webAreas[0], "AXURL", until: until)
            if urlError == .success, let value {
                if CFGetTypeID(value) == CFURLGetTypeID() { rawURL = (value as! CFURL as URL).absoluteString }
                else if CFGetTypeID(value) == CFStringGetTypeID() { rawURL = value as? String }
            }
        }
        // The person may have switched during the walk: hold the read to the
        // same process, front app and window after it, inside the budget.
        guard Self.now() < until, nativeProcessStartIdentity(pid) == start else { return .unreadable }
        if let late = front() { return late }
        guard serverWindow() == .ok else { return .unreadable }
        return LiveTabIdentity.read(processStart: start, windowID: id, window: window, scan: scan,
                                    rawURL: rawURL, same: { CFEqual($0, $1) })
    }
}
