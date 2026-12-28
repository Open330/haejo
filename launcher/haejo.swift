// haejo — the signed entry point, the trust anchor, and the only thing that talks
// to the privileged helper.
//
// Three properties, each of which was missing at some point and put back after
// review:
//
// 1. It is a PRINCIPAL, not a relay someone else can drive. An earlier design
//    had a separate signed broker; any process could run that broker and feed
//    it well-formed JSON, and the helper — which only asks "is this the broker
//    binary?" — accepted. So the privileged channel lives here, in the process
//    that is already the trust anchor, and the child receives it as an
//    INHERITED socket it cannot obtain any other way.
//
// 2. It is NARROW. Being signed is not a licence to forward anything: only the
//    L2 vocabulary passes, every field is checked by name and type, and the AX
//    action names that reach AXUIElementPerformAction are enumerated. Nothing
//    that crosses can carry a path, a command or a URL.
//
// 3. It cannot be redirected. The interpreter and module are fixed, resolved
//    from the real executable path (not argv[0], which the caller chooses), run
//    isolated so the caller's directory is not on sys.path, with an allowlisted
//    environment and a fixed PATH.
//
// What running this still buys a caller is the Haejo command surface — flows,
// which are declarative, policy-checked, shown on screen and interruptible —
// not raw control of the accessibility API.

import Foundation
import Darwin
import Security
import AppKit

// MARK: - Where we are

func executablePath() -> String {
    var size = UInt32(4096)
    var buf = [CChar](repeating: 0, count: Int(size))
    guard _NSGetExecutablePath(&buf, &size) == 0 else { return "" }
    return String(cString: buf)
}

let exe = URL(fileURLWithPath: executablePath()).resolvingSymlinksInPath()
guard !exe.path.isEmpty else {
    FileHandle.standardError.write(Data("haejo: 실행 경로를 확인하지 못했습니다\n".utf8))
    exit(2)
}
let root = exe.deletingLastPathComponent().deletingLastPathComponent()
let python = root.appendingPathComponent(".venv/bin/python")
let helperApp = root.appendingPathComponent("helper/Haejo Helper.app")

// Haejo Live is admitted (or refused) before anything else is created: the
// argv shape, the private pipes and the signed menu app as the direct parent.
// An ordinary invocation is untouched, except that it may not spell its way
// into the live command (see HaejoLive below).
// The tab watch is admitted the same way, first: its name is never the
// ordinary CLI and it never involves Python (see HaejoLiveTabWatch).
let liveTabWatch = HaejoLiveTabWatch.admitOrExit(CommandLine.arguments)
let liveDirective = HaejoLive.admitOrExit(CommandLine.arguments)

if liveTabWatch == nil {
guard FileManager.default.isExecutableFile(atPath: python.path) else {
    FileHandle.standardError.write(Data(
        "haejo: \(python.path) 이 없습니다. `uv sync` 를 먼저 실행하세요.\n".utf8))
    exit(2)
}
}

// MARK: - Message vetting

// `ask` is answered by this process, never forwarded: the child asks a
// question, we put it to a model out here where the user's PATH still exists,
// and hand back the text. That is the whole reason the child's PATH is fixed —
// it holds screen content, which is exactly what must not be able to choose
// what runs. Asking needs neither the helper channel nor a program name.
let allowedTypes: Set<String> = ["ask_cancel","release_targets","task_release","foreground_begin","foreground_end","window_list","tab_select","ping", "list_targets", "observe", "act",
                                 "probe", "selection", "ask", "document_text", "document_mode", "document_window_status", "document_rtf_export", "document_attachment_metadata", "save_panel", "menu_state",
                                 "menu_items", "capture", "readiness_read_cost", "readiness_preflight"]
// The largest complete document this channel will carry, in UTF-16 units. The
// same ceiling the helper enforces: a budget is a promise about how much this
// process will allocate, so both ends have to mean the same number.
let maxDocumentUTF16Units = 1_000_000
// Per-action exact schemas, not a union of every field. A union let `click`
// arrive carrying `text`, `action` and `pages` as well (advisor finding);
// requiring an exact key set makes each action mean one thing.
//
// `press_key` is here now, and narrowly: a NAMED set of six keys that move the
// focus ring, validated against the same list the helper checks. Escape is not
// among them — it is how the person stops this helper, and a key the agent can
// also press makes "the user pressed Esc" indistinguishable from "the agent
// did". Both sides validate, because the helper holds the grant and does not
// depend on a caller having filtered on its behalf.
//
// A generic key primitive stays out: even a window-bound key must be from
// the named navigation set. An unrestricted key turns an input field into
// a command channel —
// Return commits, and a modifier combination invokes. When it returns it should
// return split into a navigation capability and an explicit submit/shortcut one,
// so a recipe can fill a form without also being able to execute. Most of what
// people reached for it to do — save, copy, open — is a named menu command, and
// `menu` expresses those without a keystroke primitive at all.
let actionSchema: [String: (required: Set<String>, optional: Set<String>)] = [
    // `element_index` OR `point` for anything that acts on one element: a
    // coordinate is an address that has not been resolved yet, which is how a
    // control that draws itself and exposes no AX element becomes reachable.
    // Exactly one of the two, checked below — both would be two answers to one
    // question. `prepare_window` is not in the set on purpose: it takes a
    // WINDOW, and a point inside one resolves to whatever is drawn there.
    // `route: "pointer"` asks for real pointer events on an observed element
    // (a control that opens on pointerdown and answers AXPress with nothing).
    "click":            (["name"], ["element_index", "point", "window_index", "route"]),
    "click_point":      (["name", "element_index", "point"], []),
    "drag":             (["name", "element_index", "from", "to", "duration"], ["via"]),
    "resize_window":    (["name", "element_index", "width", "height"], []),
    // The global pointer, no buttons; restored afterwards (PointerHover.swift).
    "hover":            (["name", "element_index", "to", "duration", "hold"], ["via", "capture"]),
    "vroid_focus":      (["name", "element_index", "title"], []),
    "vroid_drag":       (["name", "element_index", "from", "to", "duration", "title"], ["via", "graph_bounds"]),
    // AXOpen where offered, else two window-bound clicks on the element.
    "double_click":     (["name", "element_index"], []),
    "window_input":     (["name", "element_index"], ["key", "text"]),
    "prepare_window":   (["name", "element_index"], []),
    "set_value":        (["name", "value"], ["element_index", "point", "window_index", "input_method"]),
    "type_text":        (["name", "text"], ["element_index", "point", "window_index"]),
    "scroll":           (["name", "direction"], ["element_index", "point", "window_index", "pages"]),
    "secondary_action": (["name", "action"], ["element_index", "point", "window_index"]),
    // `menu` carries a title path instead of an element index: menu items are
    // not in the observation, because an app's whole menu bar is thousands of
    // items and paying for it on every observe would make the cheap path
    // expensive. The path is what distinguishes File > Save from File > Move to
    // Trash, so it is vetted as strictly as an element index would be.
    "menu":             (["name", "path"], ["focused_document", "text"]),
    // Finder only (the helper checks): an existing folder's absolute path,
    // opened by LaunchServices without activating Finder — no keys, no sheet.
    "open_folder":      (["name", "path"], []),
    // Registered files into a page's file control through the open panel it
    // shows: absolute paths with the SHA-256 pinned at registration, which the
    // helper checks again before it chooses.
    "choose_files":     (["name", "element_index", "files"], []),
    "reopen_window":    (["name"], []),
    // The app's own menu bar icon (AXExtrasMenuBar), pressed through AX; the
    // optional title picks one icon when the app shows several.
    "status_item":      (["name"], ["title"]),
    "close_menu":       (["name"], []),
    // Reads the screen and changes nothing, so it carries no target at all.
    // `element_index` is optional here, not forbidden: a read of one named
    // element is how a batch answers with the screen AFTER its earlier
    // actions, and refusing the field made that unreachable through the signed
    // path while it worked in-process (peer request).
    "read":             (["name"], ["element_index", "point", "window_index"]),
    // Keys are bound to the observed app input, never global focus.
    "press_key":        (["name", "key", "element_index"], []),
    // `value` is accepted for shape-compatibility with the browser's
    // select_option, and must equal `option_label`: a native menu item has a
    // title and nothing behind it, so there is no value space to name.
    "select_option":    (["name", "element_index", "option_label"], ["value"]),
    // The two-step form. `open_select` opens a popup and stops — it names no
    // option because the whole reason it exists is that the caller does not
    // yet know what is in there.
    "open_select":      (["name", "element_index"], ["opening_action"]),
    // And this one chooses, from the observation that followed. `value` is
    // accepted only for shape-compatibility with the browser and must equal
    // `option_label`, for the same reason it must in `select_option`.
    "select_custom_option": (["name", "element_index", "option_label"], ["value"]),
]

// The vetting helpers below run on the connection thread as well as the main
// one, so they are @Sendable: without it this is a warning today and an error
// under the Swift 6 language mode. They hold no state, which is what makes the
// annotation honest rather than a silencer.

/// Text that is inserted must stay text. A newline or carriage return is what
/// turns an insertion into a submission, and control characters are not
/// something a person types into a form.
@Sendable func isPlainText(_ s: String) -> Bool {
    !s.unicodeScalars.contains { $0.value < 0x20 || $0.value == 0x7F }
}

/// A menu path: up to six levels, each one title or a few localized
/// alternatives. Bounded because the path is the whole address of the command —
/// it is to `menu` what element_index is to `click`.
@Sendable func isMenuPath(_ v: Any) -> Bool {
    guard let path = v as? [Any], !path.isEmpty, path.count <= 6 else { return false }
    func title(_ t: Any) -> Bool {
        guard let s = t as? String else { return false }
        return !s.isEmpty && s.count <= 200 && isPlainText(s)
    }
    for element in path {
        if title(element) { continue }
        guard let alts = element as? [Any], !alts.isEmpty, alts.count <= 8,
              alts.allSatisfy(title) else { return false }
    }
    return true
}
// An AX action name goes straight to AXUIElementPerformAction, so it is an
// escape hatch unless enumerated.
let allowedAXActions: Set<String> = ["AXPress", "AXShowMenu", "AXIncrement",
                                     "AXDecrement", "AXConfirm", "AXCancel"]
let topLevelKeys: Set<String> = ["sensitive_input_authorized", "window_scope_id","credential_origin", "save_panel_token", "window_input_authorized", "coordinate_authorized", "submit_authorized", "click_deadline_uptime", "type", "obs_id", "target", "action", "mode",
                                 "require_window", "window_identity", "reveal", "prompt", "image", "model", "json", "path",
                                 "expect", "element_index", "provider", "tab",
                                 "document_token", "document_path", "max_utf16_units", "timeout_seconds",
                                 "window_index", "window_element_index", "panel_token", "require_format", "element_indices", "read_strategy", "titlebar_probe", "cancel_id", "continuation", "commit_element_index", "app_control_target"]

// What a caller may claim its target still is. Reading one element's own
// attributes is about a millisecond; re-walking Mail's tree to find out is
// nine and a half SECONDS, measured. So the claim travels with the action and
// the helper checks it there — which also leaves no gap between checking and
// acting. It names attributes to compare, never a program or a permission.
let expectKeys: Set<String> = ["role", "label", "attribute", "enabled", "value",
                               "no_modal", "selection"]
// Which attribute a label was read from, so the check compares that one
// exactly instead of searching a rendered line for a substring.
let expectAttributes: Set<String> = ["Title", "Description", "Value", "Help",
                                     "Identifier", "Placeholder", "Subrole", "URL"]

// The only keys that may be asked for. Spelled out rather than parsed from a
// modifier grammar: a grammar is how `cmd+q` becomes reachable by spelling.
let navigationKeys: Set<String> = ["Tab", "shift+Tab", "Up", "Down",
                                   "Left", "Right"]
// Commit keys, kept apart from navigation (see the note on actionSchema).
let submitKeys: Set<String> = ["Return"]

// A question is a string and nothing else. No program, no arguments, no
// environment — the child names none of those, here or anywhere.
let maxPromptBytes = 400_000

// Which providers a question may ask for. The child names one of these or
// none; it never names a program, a path or an argument. Kept in step with
// `haejo/authoring.py::PROVIDER_ORDER`.
let knownProviders: Set<String> = ["auto", "claude", "codex", "opencode", "gemini", "cxweb"]

@Sendable func isInt(_ v: Any) -> Bool {
    // CFBoolean bridges to NSNumber, so a bare NSNumber test would let `true`
    // through where an index is expected.
    guard let n = v as? NSNumber else { return false }
    guard CFGetTypeID(n) != CFBooleanGetTypeID() else { return false }
    // And 1.5 is an NSNumber too. An index that is not a whole number is not a
    // smaller index — it is a value nothing downstream has a rule for, and
    // JSONSerialization hands it over without complaint (peer request).
    let d = n.doubleValue
    guard d.isFinite, d == d.rounded(.towardZero) else { return false }
    return abs(d) <= 9_007_199_254_740_992      // beyond this, not exact
}

/// A per-request id the child chose for one in-flight ask. Only the child on
/// this private socketpair can send it, and a cancel naming any other id is
/// ignored, so a stale cancel can never stop a later request.
@Sendable func askCancelIDIsValid(_ raw: Any) -> Bool {
    guard let id = raw as? String, (16...64).contains(id.utf8.count) else { return false }
    return id.unicodeScalars.allSatisfy { ("a"..."z").contains($0) || ("0"..."9").contains($0) || $0 == "-" }
}

func vetted(_ request: [String: Any]) -> String? {
    guard let type = request["type"] as? String else { return "type 없음" }
    guard allowedTypes.contains(type) else { return "허용되지 않은 type: \(type)" }
    // Task identity: IDs that haejo/task.py validated, on a request that names
    // a target (or ends the task's claims). The per-type field checks below
    // look at the request without them.
    var msg = request
    let task = msg.removeValue(forKey: "task_id"), invocation = msg.removeValue(forKey: "invocation_id")
    if task != nil || invocation != nil || type == "task_release" {
        guard (task as? String)?.range(of: "^t-[0-9a-f]{24}$", options: .regularExpression) != nil,
              type == "task_release" ? invocation == nil && msg.count == 1 : msg["target"] is String,
              invocation == nil || (invocation as? String)?.range(of: "^[0-9a-f]{32}$", options: .regularExpression) != nil
        else { return "invalid task identity" }
        if type == "task_release" { return nil }
    }
    // How long the request may stay in line for its app, window and input
    // (helper/TaskClaims.swift): 1...120 s, on a request that names a target.
    if let wait = msg.removeValue(forKey: "lease_wait_seconds") {
        guard msg["target"] is String, let number = wait as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              number.doubleValue.isFinite, (1...120).contains(number.doubleValue) else { return "invalid lease wait" }
    }
    for key in msg.keys where !topLevelKeys.contains(key) {
        return "허용되지 않은 최상위 필드: \(key)"
    }
    // One bundle id the helper asks macOS about, on a ping and nothing else.
    if let raw = msg["app_control_target"] {
        guard type == "ping", (raw as? String)?.range(of: "^[A-Za-z0-9][A-Za-z0-9.-]{0,254}\\z",
                                                      options: .regularExpression) != nil else {
            return "invalid app control target"
        }
    }
    if let raw = msg["reveal"] {
        guard type == "observe", let labels = raw as? [String], (1...8).contains(labels.count),
              labels.allSatisfy({ !$0.isEmpty && $0.unicodeScalars.count <= 256 &&
                  $0.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil }) else {
            return "invalid observe reveal labels"
        }
    }
    if ["foreground_begin","foreground_end"].contains(type), Set(msg.keys) != Set(["type","target"]) {
        return "invalid foreground lease fields"
    }
    if type == "release_targets", Set(msg.keys) != Set(["type"]) {
        return "invalid release_targets fields"
    }
    if type == "window_list", !Set(msg.keys).isSubset(of:["type","target"]) {
        return "invalid window_list fields"
    }
    // One tab of the pinned browser window: its place in the tab bar, the
    // title the listing gave it, and optionally one named route.
    if type == "tab_select" || msg["tab"] != nil {
        guard type == "tab_select", Set(msg.keys) == Set(["type","target","window_scope_id","tab"]),
              let tab = msg["tab"] as? [String:Any], Set(tab.keys).isSubset(of:["index","title","route"]),
              let index = tab["index"] as? NSNumber, CFGetTypeID(index) != CFBooleanGetTypeID(),
              index.doubleValue == Double(index.intValue), (0..<4096).contains(index.intValue),
              tab["title"] == nil || (tab["title"] as? String).map({ $0.utf16.count <= 512 }) == true,
              tab["route"] == nil || ["ax_press","window_pointer","front_pointer"].contains(tab["route"] as? String ?? "")
        else { return "invalid tab_select fields" }
    }
    if let raw = msg["window_scope_id"] {
        guard ["observe","act","probe","tab_select"].contains(type), let n = raw as? NSNumber,
              CFGetTypeID(n) != CFBooleanGetTypeID(), n.doubleValue.isFinite, n.doubleValue == Double(n.uint32Value),
              n.uint32Value > 0 else { return "invalid window_scope_id" }
    }
    if let value = msg["window_identity"] {
        guard type == "observe", CFGetTypeID(value as CFTypeRef) == CFBooleanGetTypeID() else {
            return "window_identity requires an observe boolean"
        }
    }
    if (msg["read_strategy"] != nil || msg["titlebar_probe"] != nil) && type != "readiness_preflight" {
        return "read strategy is diagnostic-only"
    }
    if type == "readiness_preflight" {
        let fields = Set(["type","target","obs_id","element_index"])
        guard fields.isSubset(of: Set(msg.keys)), Set(msg.keys).isSubset(of: fields.union(["read_strategy", "titlebar_probe"])),
              msg["read_strategy"] == nil || ["batch","single"].contains(msg["read_strategy"] as? String ?? ""),
              msg["titlebar_probe"] == nil || CFGetTypeID(msg["titlebar_probe"]! as CFTypeRef) == CFBooleanGetTypeID(),
              let target = msg["target"] as? String,
              ["com.apple.finder","open330.haejo.modality-fixture"].contains(target),
              let obs = msg["obs_id"] as? String, !obs.isEmpty, obs.count <= 128,
              let value = msg["element_index"], isInt(value), let number = value as? NSNumber,
              !CFNumberIsFloatType(number as CFNumber), (0..<2500).contains(number.intValue) else {
            return "invalid readiness preflight request"
        }
        return nil
    }
    if type == "readiness_read_cost" {
        guard Set(msg.keys) == Set(["type","target","obs_id","element_indices"]),
              msg["target"] as? String == "com.apple.finder",
              let obs = msg["obs_id"] as? String, !obs.isEmpty, obs.count <= 128,
              let values = msg["element_indices"] as? [Any], (1...16).contains(values.count) else {
            return "invalid readiness cost request"
        }
        var indices: Set<Int> = []
        for value in values {
            guard isInt(value), let number = value as? NSNumber,
                  !CFNumberIsFloatType(number as CFNumber),
                  (0..<2500).contains(number.intValue), indices.insert(number.intValue).inserted else {
                return "invalid readiness cost indices"
            }
        }
        return nil
    }
    if msg["element_indices"] != nil { return "element_indices is only for readiness cost" }
    if msg["image"] != nil || msg["model"] != nil {
        guard type == "ask", let image = msg["image"] as? [String: Any],
              Set(image.keys) == Set(["media_type", "data"]),
              image["media_type"] as? String == "image/png",
              let encoded = image["data"] as? String,
              encoded.utf8.count <= 4 * ((5 * 1024 * 1024 + 2) / 3),
              let bytes = Data(base64Encoded: encoded), !bytes.isEmpty,
              bytes.count <= 5 * 1024 * 1024,
              bytes.starts(with: [137, 80, 78, 71, 13, 10, 26, 10]),
              bytes.base64EncodedString() == encoded,
              let provider = msg["provider"] as? String,
              ["claude", "codex"].contains(provider) else { return "invalid image request" }
        if let raw = msg["model"] {
            guard let model = raw as? String, !model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  model.utf8.count <= 128, !model.hasPrefix("-"),
                  !model.unicodeScalars.contains(where: { $0.value < 32 || $0.value == 127 }) else {
                return "invalid image model"
            }
        }
    }
    if let action=msg["action"] as? [String:Any],let method=action["input_method"] {
        guard type=="act",action["name"] as? String=="set_value",method as? String=="paste",
              action["element_index"] != nil,action["point"]==nil,
              msg["sensitive_input_authorized"] as? Bool==true || msg["credential_origin"] is String else {return "invalid paste input"}
    }
    if let raw=msg["sensitive_input_authorized"] {
        guard type=="act", let value=raw as? NSNumber,
              CFGetTypeID(value)==CFBooleanGetTypeID(), value.boolValue,
              let action=msg["action"] as? [String:Any],
              ["set_value","type_text"].contains(action["name"] as? String ?? ""),
              let index=action["element_index"] as? NSNumber,
              CFGetTypeID(index) != CFBooleanGetTypeID(), index.doubleValue==Double(index.intValue),index.intValue>=0 else {
            return "credential approval required"
        }
    }
    if let raw = msg["credential_origin"] {
        guard type == "act", let origin = raw as? String, origin.utf8.count <= 2048,
              let action = msg["action"] as? [String:Any],
              ["set_value","click","read"].contains(action["name"] as? String ?? ""),
              let index = action["element_index"], isInt(index),
              ((index as? NSNumber)?.intValue ?? -1) >= 0 else { return "invalid credential scope" }
    }
    if msg["window_input_authorized"] != nil || (msg["action"] as? [String:Any])?["name"] as? String == "window_input" {
        guard type == "act", (msg["action"] as? [String:Any])?["name"] as? String == "window_input",
              let value = msg["window_input_authorized"] as? NSNumber,
              CFGetTypeID(value) == CFBooleanGetTypeID(), value.boolValue else {
            return "opaque window input authorization required"
        }
    }
    if msg["coordinate_authorized"] != nil || ["click_point", "drag", "hover", "vroid_drag", "vroid_focus"].contains((msg["action"] as? [String:Any])?["name"] as? String ?? "") {
        guard type == "act", ["click_point", "drag", "hover", "vroid_drag", "vroid_focus"].contains((msg["action"] as? [String:Any])?["name"] as? String ?? ""),
              let value = msg["coordinate_authorized"] as? NSNumber,
              CFGetTypeID(value) == CFBooleanGetTypeID(), value.boolValue else {
            return "coordinate authorization required"
        }
    }
    if msg["submit_authorized"] != nil {
        guard type == "act", let action = msg["action"] as? [String:Any],
              action["name"] as? String == "press_key", action["key"] as? String == "Return",
              let value = msg["submit_authorized"] as? NSNumber,
              CFGetTypeID(value) == CFBooleanGetTypeID(), value.boolValue else {
            return "submit authorization is only for press_key Return"
        }
    }
    if type != "save_panel" && (["panel_token", "require_format", "commit_element_index"].contains(where: { msg[$0] != nil })
            || (msg["window_element_index"] != nil && type != "document_text")) {
        // document_text may name an observed window too; its own rule below
        // requires obs_id with it and forbids a token or path alongside.
        return "저장 패널 필드는 save_panel 에만 허용됩니다"
    }
    if let raw = msg["save_panel_token"] {
        guard type == "act", let token = raw as? String, !token.isEmpty, token.count <= 128,
              let action = msg["action"] as? [String:Any],
              Set(action.keys) == Set(["name", "element_index"]),
              action["name"] as? String == "click", isInt(action["element_index"] as Any),
              let index = action["element_index"] as? NSNumber, index.intValue >= 0 else {
            return "invalid save panel dispatch guard"
        }
    }
    if msg["document_token"] != nil && !["observe", "document_text", "document_mode", "document_window_status", "document_rtf_export", "document_attachment_metadata", "save_panel"].contains(type) {
        return "document_token 은 observe/document_text/save_panel 에만 허용됩니다"
    }
    if msg["document_path"] != nil && type != "document_text" {
        return "document_path 는 document_text 에만 허용됩니다"
    }
    if msg["path"] != nil && !["menu_state", "menu_items"].contains(type) {
        return "최상위 path 는 menu_state/menu_items 에만 허용됩니다"
    }
    if type == "menu_state" || type == "menu_items" {
        guard Set(msg.keys) == Set(["type", "target", "path"]),
              let target = msg["target"] as? String, !target.isEmpty,
              let path = msg["path"],
              isMenuPath(path) || (type == "menu_items" && (path as? [Any])?.isEmpty == true) else {
            return "menu_state 형식 오류"
        }
    }
    if type == "selection" {
        guard msg["target"] is String else { return "selection 에 target 없음" }
    }
    if type == "capture" {
        // One observed window, named by the observation that described it.
        // No path, no region, no display — the narrowing is the contract, so
        // the channel checks it rather than trusting the helper to.
        guard Set(msg.keys).isSubset(of: ["type", "target", "obs_id", "window_index", "element_index", "timeout_seconds"]),
              !(msg["window_index"] != nil && msg["element_index"] != nil),
              let target = msg["target"] as? String, !target.isEmpty,
              let obsID = msg["obs_id"] as? String, !obsID.isEmpty, obsID.count <= 128 else {
            return "capture 형식 오류"
        }
        if let raw = msg["window_index"] {
            guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
                  number.doubleValue == Double(number.intValue),
                  number.intValue >= 0, number.intValue < 64 else {
                return "capture window_index 오류"
            }
        }
        // The observed Window element's own index; the helper maps it to the
        // window through the same observation (obs_id), so it names nothing new.
        if let raw = msg["element_index"] {
            guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
                  number.doubleValue == Double(number.intValue),
                  number.intValue >= 0, number.intValue < 100_000 else {
                return "capture element_index 오류"
            }
        }
        if let raw = msg["timeout_seconds"] {
            guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
                  number.doubleValue.isFinite, number.doubleValue > 0,
                  number.doubleValue <= 10 else { return "capture timeout 오류" }
        }
    }
    if type == "probe" {
        guard msg["obs_id"] is String, msg["target"] is String,
              isInt(msg["element_index"] as Any) else { return "probe 형식 오류" }
    }
    if msg["cancel_id"] != nil, !["ask", "ask_cancel"].contains(type) {
        return "cancel_id 는 ask 전용입니다"
    }
    if let raw = msg["cancel_id"], !askCancelIDIsValid(raw) { return "cancel_id 형식 오류" }
    if let raw = msg["continuation"] {
        // An opaque helper-issued page cursor: observe only, never alongside
        // reveal/window_identity, and nothing but its own closed alphabet.
        guard type == "observe", msg["reveal"] == nil, msg["window_identity"] == nil,
              let cursor = raw as? String, (3...128).contains(cursor.utf8.count),
              cursor.unicodeScalars.allSatisfy({ ("a"..."z").contains($0) || ("0"..."9").contains($0) }) else {
            return "continuation 형식 오류"
        }
    }
    if type == "ask_cancel", Set(msg.keys) != Set(["type", "cancel_id"]) {
        return "ask_cancel 형식 오류"
    }
    if type == "ask" {
        guard let p = msg["prompt"] as? String else { return "ask 에 prompt 없음" }
        guard !p.isEmpty else { return "빈 prompt" }
        guard p.utf8.count <= maxPromptBytes else { return "prompt 가 너무 깁니다" }
        if let j = msg["json"], !(j is Bool) { return "json 형식 오류" }
        guard modelTimeout(msg["timeout_seconds"]) != nil else { return "invalid model timeout" }
        if let pv = msg["provider"] {
            // A name from a fixed list, never a path or an argument: the child
            // holds screen content and must not get to say what runs.
            guard let name = pv as? String, knownProviders.contains(name) else {
                return "알 수 없는 provider"
            }
        }
    }
    if type == "save_panel" {
        // Exactly one of: the panel's window, or its observed commit button.
        let byCommit = msg["commit_element_index"] != nil
        guard let target = msg["target"] as? String, !target.isEmpty,
              let obsID = msg["obs_id"] as? String, !obsID.isEmpty, obsID.count <= 128,
              byCommit != (msg["window_element_index"] != nil),
              let index = msg[byCommit ? "commit_element_index" : "window_element_index"], isInt(index),
              let number = index as? NSNumber, number.intValue >= 0, number.intValue < 5000 else {
            return "save_panel 관측 형식 오류"
        }
        if let raw = msg["require_format"], CFGetTypeID(raw as CFTypeRef) != CFBooleanGetTypeID() {
            return "require_format 은 boolean 이어야 합니다"
        }
        if let raw = msg["panel_token"] {
            guard let token = raw as? String, !token.isEmpty, token.count <= 128 else { return "panel_token 형식 오류" }
        }
        if let raw = msg["document_token"] {
            guard target == "com.apple.TextEdit", let token = raw as? String,
                  !token.isEmpty, token.count <= 128 else { return "save_panel document_token 형식 오류" }
        }
        for key in msg.keys where !["type", "target", "obs_id", "window_element_index", "commit_element_index", "panel_token", "require_format", "document_token"].contains(key) {
            return "save_panel 에 허용되지 않은 필드"
        }
    }
    if type == "document_text" {
        // Reading only, and only TextEdit — the same target restriction the
        // in-process reader states, checked here so a different bundle id
        // never reaches the helper at all.
        guard let target = msg["target"] as? String else { return "document_text 에 target 없음" }
        guard target == "com.apple.TextEdit" else {
            return "document_text 는 TextEdit 만 지원합니다"
        }
        if let token = msg["document_token"] {
            guard let text = token as? String, !text.isEmpty, text.count <= 128 else {
                return "document_token 형식 오류"
            }
        }
        if let raw = msg["document_path"] {
            guard msg["document_token"] == nil, let path = raw as? String,
                  path.hasPrefix("/"), !path.hasPrefix("//"), !path.contains("\\"),
                  path.utf8.count <= 4096,
                  !path.unicodeScalars.contains(where: { $0.value < 32 || $0.value == 127 }) else {
                return "document_path 형식 오류"
            }
        }
        if let budget = msg["max_utf16_units"] {
            // Rejected here rather than clamped: a caller that asked for a
            // gigabyte should be told no, not quietly given something else.
            guard isInt(budget), let n = budget as? NSNumber,
                  n.intValue >= 0, n.intValue <= maxDocumentUTF16Units else {
                return "max_utf16_units 형식 오류"
            }
        }
        if msg["obs_id"] != nil || msg["window_element_index"] != nil {
            // One explicit window of the current observation, never with a
            // token or path: the helper pins that window's body itself.
            guard msg["document_token"] == nil, msg["document_path"] == nil,
                  let obs = msg["obs_id"] as? String, !obs.isEmpty, obs.count <= 128,
                  let raw = msg["window_element_index"], isInt(raw), let n = raw as? NSNumber,
                  n.intValue >= 0, n.intValue < 5000 else {
                return "document_text window selector 형식 오류"
            }
        }
        for key in msg.keys where !["type", "target", "document_token", "document_path",
                                    "max_utf16_units", "obs_id", "window_element_index"].contains(key) {
            return "document_text 에 허용되지 않은 필드: \(key)"
        }
    }
    if type == "document_mode" {
        guard Set(msg.keys) == Set(["type", "target", "document_token"]),
              msg["target"] as? String == "com.apple.TextEdit",
              let token = msg["document_token"] as? String, !token.isEmpty, token.count <= 128 else {
            return "invalid document mode request"
        }
    }
    if type == "document_window_status" {
        guard Set(msg.keys) == Set(["type", "target", "document_token"]),
              msg["target"] as? String == "com.apple.TextEdit",
              let token = msg["document_token"] as? String, !token.isEmpty, token.count <= 128 else {
            return "invalid document window status request"
        }
    }
    if type == "document_rtf_export" || type == "document_attachment_metadata" {
        guard Set(msg.keys).isSubset(of:["type","target","document_token","max_utf16_units","timeout_seconds"]),
              msg["target"] as? String == "com.apple.TextEdit",
              let token = msg["document_token"] as? String, !token.isEmpty, token.count <= 128 else {
            return "invalid document RTF export"
        }
        if let raw = msg["max_utf16_units"] {
            guard isInt(raw), let number = raw as? NSNumber, !CFNumberIsFloatType(number as CFNumber), number.intValue >= 0,
                  number.intValue <= (type == "document_attachment_metadata" ? 100_000 : maxDocumentUTF16Units) else { return "invalid document evidence text budget" }
        }
        if let raw = msg["timeout_seconds"] {
            guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
                  number.doubleValue.isFinite, number.doubleValue > 0, number.doubleValue <= 6 else {
                return "invalid RTF export timeout"
            }
        }
    }
    if type == "observe" {
        guard msg["target"] is String else { return "observe 에 target 없음" }
        if let raw = msg["document_token"] {
            guard msg["target"] as? String == "com.apple.TextEdit", let token = raw as? String,
                  !token.isEmpty, token.count <= 128 else { return "document_token 형식 오류" }
        }
        if let rw = msg["require_window"], !(rw is Bool) {
            return "require_window 형식 오류"
        }
    }
    if let raw = msg["click_deadline_uptime"] {
        guard type == "act", let action = msg["action"] as? [String: Any],
              ["click", "click_point", "drag", "hover", "vroid_drag", "vroid_focus", "prepare_window", "press_key", "window_input"].contains(action["name"] as? String ?? ""),
              let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              number.doubleValue.isFinite, number.doubleValue > 0 else {
            return "invalid click deadline"
        }
    }
    if type == "act" {
        if let e = msg["expect"] {
            guard let d = e as? [String: Any] else { return "expect 형식 오류" }
            for k in d.keys where !expectKeys.contains(k) {
                return "허용되지 않은 expect 필드: \(k)"
            }
            if let r = d["role"], !(r is String) { return "expect.role 형식 오류" }
            if let l = d["label"], !(l is String) { return "expect.label 형식 오류" }
            if let value = d["value"] {
                guard let text = value as? String, text.utf8.count <= 16384 else { return "expect.value 형식 오류" }
            }
            if let n = d["no_modal"], !(n is Bool) { return "expect.no_modal 형식 오류" }
            if let en = d["enabled"], !(en is Bool) { return "expect.enabled 형식 오류" }
            if let at = d["attribute"] {
                guard let name = at as? String, expectAttributes.contains(name) else {
                    return "expect.attribute 가 알려진 속성이 아닙니다"
                }
            }
            if let sd = d["selection"] {
                guard let t = sd as? String, t.count <= 64 else {
                    return "expect.selection 형식 오류"
                }
            }
        }
        guard msg["obs_id"] is String, msg["target"] is String,
              let action = msg["action"] as? [String: Any],
              let name = action["name"] as? String else { return "act 형식 오류" }
        guard let schema = actionSchema[name] else {
            return "허용되지 않은 action: \(name)"
        }
        let keys = Set(action.keys)
        if !schema.required.isSubset(of: keys) {
            return "\(name) 에 필수 필드 누락: \(schema.required.subtracting(keys))"
        }
        if !keys.isSubset(of: schema.required.union(schema.optional)) {
            return "\(name) 에 허용되지 않은 필드: "
                 + "\(keys.subtracting(schema.required.union(schema.optional)))"
        }
        // Every action that acts on one element accepts either address.
        // `read` is the exception that may carry neither: a bare read is about
        // the screen, not about an element.
        let pointAddressable: Set<String> = ["click", "set_value", "type_text",
                                             "scroll", "secondary_action", "read"]
        if pointAddressable.contains(name) {
            let byIndex = action["element_index"] != nil
            let byPoint = action["point"] != nil
            if byIndex && byPoint {
                return "\(name) 은 element_index 또는 point 중 하나만 받습니다"
            }
            if !byIndex && !byPoint && name != "read" {
                return "\(name) 에 element_index 또는 point 가 필요합니다"
            }
            if byPoint {
                guard let raw = action["point"] as? [String: Any],
                      Set(raw.keys) == Set(["x", "y"]),
                      let x = raw["x"] as? NSNumber, let y = raw["y"] as? NSNumber,
                      CFGetTypeID(x) != CFBooleanGetTypeID(),
                      CFGetTypeID(y) != CFBooleanGetTypeID(),
                      x.doubleValue.isFinite, y.doubleValue.isFinite,
                      x.doubleValue >= 0, y.doubleValue >= 0,
                      x.doubleValue <= 100_000, y.doubleValue <= 100_000 else {
                    return "point 은 {x, y} 의 유한한 0 이상 숫자여야 합니다"
                }
            } else if action["window_index"] != nil {
                return "window_index 는 point 와 함께만 씁니다"
            }
        } else if name == "click_point" {
            guard let point = action["point"] as? [String:Any], Set(point.keys) == Set(["x","y"]),
                  let x = point["x"] as? NSNumber, let y = point["y"] as? NSNumber,
                  CFGetTypeID(x) != CFBooleanGetTypeID(), CFGetTypeID(y) != CFBooleanGetTypeID(),
                  x.doubleValue.isFinite, y.doubleValue.isFinite, x.doubleValue >= 0, y.doubleValue >= 0 else {
                return "invalid window-relative coordinate"
            }
        } else if action["point"] != nil || action["window_index"] != nil {
            return "\(name) 은 point 를 받지 않습니다"
        }
        if name == "click", let route = action["route"] {
            guard route as? String == "pointer", action["element_index"] != nil, action["point"] == nil else {
                return "click route 는 element_index 와 함께 \"pointer\" 만 받습니다"
            }
        }
        if name == "window_input" {
            guard let index = action["element_index"] as? NSNumber,
                  CFGetTypeID(index) != CFBooleanGetTypeID(),
                  !CFNumberIsFloatType(unsafeBitCast(index, to: CFNumber.self)),
                  index.doubleValue.isFinite, index.doubleValue >= 0 else { return "opaque input requires a Window index" }
            if Set(action.keys) == Set(["name", "element_index", "key"]) {
                guard let key = action["key"] as? String, navigationKeys.contains(key) else { return "invalid opaque navigation key" }
            } else if Set(action.keys) == Set(["name", "element_index", "text"]), let text = action["text"] as? String {
                guard !text.isEmpty, text.utf16.count <= 64, !text.unicodeScalars.contains(where: {
                    $0.properties.generalCategory == .control || $0.value == 0x2028 || $0.value == 0x2029 || (0xF700...0xF8FF).contains($0.value)
                }) else { return "invalid opaque Unicode text" }
            } else { return "opaque input requires exactly one key or text" }
        }
        if name == "press_key" {
            guard let key = action["key"] as? String else { return "key 형식 오류" }
            // Return is the explicit submit key the note above asked for, split
            // from navigation: passed on for press_key only (never window_input),
            // and the helper takes it only into the Go to Folder sheet's path
            // field — the launcher cannot see roles, so the scoping is there.
            guard navigationKeys.contains(key) || submitKeys.contains(key) else {
                return "탐색 키가 아닙니다: \(key)"
            }
        }
        // An expectation about an element, on an action that names none, is a
        // condition nothing can check. Refused here as well as in the helper,
        // because silently dropping it is how a caller comes to believe its
        // checks ran.
        let takesElement = schema.required.contains("element_index")
                        || schema.optional.contains("element_index")
        if !takesElement, let e = msg["expect"] as? [String: Any] {
            for field in ["role", "label", "attribute", "enabled", "value"]
            where e[field] != nil {
                return "\(name) 은 대상 요소를 지정하지 않는데 expect.\(field) 가 있습니다"
            }
        }
        for (k, v) in action {
            switch k {
            case "opening_action":
                guard let opening=v as? String,["AXShowMenu","AXPress"].contains(opening) else {
                    return "opening_action 형식 오류"
                }
            case "key", "option_label":
                if !(v is String) { return "\(k) 형식 오류" }
            case "name", "direction": if !(v is String) { return "\(k) 형식 오류" }
            case "from", "to":
                guard ["drag","vroid_drag"].contains(name) || (name == "hover" && k == "to"), let point=v as? [String:Any], Set(point.keys)==Set(["x","y"]),
                      let x=point["x"] as? NSNumber, let y=point["y"] as? NSNumber,
                      CFGetTypeID(x) != CFBooleanGetTypeID(), CFGetTypeID(y) != CFBooleanGetTypeID(),
                      x.doubleValue.isFinite,y.doubleValue.isFinite,x.doubleValue>=0,y.doubleValue>=0 else {
                    return "invalid drag point"
                }
            case "graph_bounds":
                guard name=="vroid_drag",let rect=v as? [String:Any],
                      Set(rect.keys)==Set(["x","y","width","height"]) else {return "invalid curve graph bounds"}
                for key in ["x","y","width","height"] {
                    guard let n=rect[key] as? NSNumber,CFGetTypeID(n) != CFBooleanGetTypeID(),
                          n.doubleValue.isFinite,n.doubleValue>=0 else {return "invalid curve graph bounds"}
                }
                guard (rect["width"] as! NSNumber).doubleValue>0,
                      (rect["height"] as! NSNumber).doubleValue>0 else {return "empty curve graph bounds"}
            case "via":
                guard ["drag","vroid_drag","hover"].contains(name), let points=v as? [[String:Any]], points.count<=12 else {
                    return "invalid drag path"
                }
                for point in points {
                    guard Set(point.keys)==Set(["x","y"]),
                          let x=point["x"] as? NSNumber, let y=point["y"] as? NSNumber,
                          CFGetTypeID(x) != CFBooleanGetTypeID(), CFGetTypeID(y) != CFBooleanGetTypeID(),
                          x.doubleValue.isFinite,y.doubleValue.isFinite,x.doubleValue>=0,y.doubleValue>=0 else {
                        return "invalid drag path point"
                    }
                }
            case "capture":
                guard name == "hover", let b=v as? NSNumber, CFGetTypeID(b) == CFBooleanGetTypeID() else {return "invalid hover capture"}
            case "duration" where name == "hover", "hold":
                guard name == "hover", let d=v as? NSNumber, CFGetTypeID(d) != CFBooleanGetTypeID(),
                      d.doubleValue.isFinite, d.doubleValue >= 0, d.doubleValue <= 2 else {return "invalid hover \(k)"}
            case "duration":
                guard ["drag","vroid_drag"].contains(name),let d=v as? NSNumber,CFGetTypeID(d) != CFBooleanGetTypeID(),
                      d.doubleValue.isFinite,d.doubleValue >= (name == "drag" ? 0.1 : 0.5),d.doubleValue<=2 else {return "invalid drag duration"}
            case "title" where name == "status_item":
                guard let t=v as? String, !t.isEmpty, t.utf8.count<=256 else { return "status_item title 형식 오류" }
            case "title":
                guard let t=v as? String,t.utf8.count<=512,
                      (name=="vroid_drag" && t.contains(".vroid")) || (name=="vroid_focus" && (t=="VRoid Studio" || t=="VRoid Studio 2.14.0" || t.hasPrefix("VRoid Studio 2.14.0 - ") && t.contains(".vroid"))) else {return "invalid VRoid title"}
            case "point":
                if !(v is [String: Any]) { return "point 형식 오류" }
            case "window_index":
                guard let n = v as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
                      n.intValue >= 0, n.intValue <= 63 else {
                    return "window_index 형식 오류"
                }
            case "input_method": if name != "set_value" || v as? String != "paste" {return "invalid paste input"}
            case "route": if name != "click" || v as? String != "pointer" { return "route 형식 오류" }
            case "width", "height":
                guard name == "resize_window",let number=v as? NSNumber,
                      CFGetTypeID(number) != CFBooleanGetTypeID(),number.doubleValue.isFinite,
                      number.doubleValue>0,number.doubleValue<=16384 else {return "invalid window size"}
            case "value": if !(v is String) { return "value 형식 오류" }
            case "text":
                guard let t = v as? String, isPlainText(t) else {
                    return "text 에 제어문자/개행은 넣을 수 없습니다"
                }
            case "action":
                guard let a = v as? String, allowedAXActions.contains(a) else {
                    return "허용되지 않은 AX action"
                }
            case "element_index", "pages": if !isInt(v) { return "\(k) 형식 오류" }
            case "focused_document":
                guard name == "menu", let text = v as? String, text.hasPrefix("/"), text.utf8.count <= 1024,
                      !text.unicodeScalars.contains(where: { $0.properties.generalCategory == .control }) else {
                    return "focused_document 형식 오류"
                }
            case "files":
                guard name == "choose_files", let list = v as? [[String: Any]], (1...16).contains(list.count),
                      list.allSatisfy({ entry in
                          guard Set(entry.keys) == Set(["path", "sha256"]),
                                let path = entry["path"] as? String, path.hasPrefix("/"), path.utf8.count <= 1024,
                                !path.unicodeScalars.contains(where: { $0.properties.generalCategory == .control }),
                                let digest = entry["sha256"] as? String, digest.utf8.count == 64,
                                digest.utf8.allSatisfy({ ($0 >= 48 && $0 <= 57) || ($0 >= 97 && $0 <= 102) }) else { return false }
                          return true
                      }) else { return "choose_files files 형식 오류" }
            case "path":
                if name == "open_folder" {
                    guard let text = v as? String, text.hasPrefix("/"), text.utf8.count <= 1024,
                          !text.unicodeScalars.contains(where: { $0.properties.generalCategory == .control }) else {
                        return "open_folder path 형식 오류"
                    }
                } else if !isMenuPath(v) { return "menu path 형식 오류" }
            default: return "허용되지 않은 필드: \(k)"
            }
        }
    }
    return nil
}

// MARK: - Socket plumbing

@Sendable func fillAddr(_ path: String) -> sockaddr_un? {
    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    let maxPath = MemoryLayout.size(ofValue: addr.sun_path) - 1
    guard path.utf8.count <= maxPath else { return nil }   // never truncate silently
    let bytes = Array(path.utf8) + [0]
    withUnsafeMutableBytes(of: &addr.sun_path) { dst in
        bytes.withUnsafeBytes { src in
            dst.copyMemory(from: UnsafeRawBufferPointer(
                start: src.baseAddress, count: min(src.count, dst.count)))
        }
    }
    return addr
}

let helperRequirement = HaejoSigning.peerRequirement(identifier: "open330.haejo.helper")

/// Authenticate the SERVER we just connected to.
///
/// A 0700 directory keeps other users out, but the threat model is a process
/// running as this same user — which can unlink and rebind the socket and
/// answer as a fake helper. Authentication has to run both ways, so the
/// launcher checks the helper's audit token exactly as the helper checks ours.
/// The kernel's account of who is on the other end of a connected socket.
@Sendable func peerToken(_ fd: Int32) -> audit_token_t? {
    var token = audit_token_t()
    var len = socklen_t(MemoryLayout<audit_token_t>.size)
    let got = withUnsafeMutablePointer(to: &token) { ptr -> Bool in
        getsockopt(fd, SOL_LOCAL, LOCAL_PEERTOKEN, ptr, &len) == 0
    }
    return got ? token : nil
}

/// Our own, so a peer's audit session can be compared against something.
@Sendable func selfAuditToken() -> audit_token_t? {
    var token = audit_token_t()
    var count = mach_msg_type_number_t(
        MemoryLayout<audit_token_t>.size / MemoryLayout<natural_t>.size)
    let kr = withUnsafeMutablePointer(to: &token) { p -> kern_return_t in
        p.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
            task_info(mach_task_self_, task_flavor_t(TASK_AUDIT_TOKEN), $0, &count)
        }
    }
    return kr == KERN_SUCCESS ? token : nil
}

/// Does the peer satisfy `requirement`? A refusal names what failed: this is
/// the check that decides whether the privileged channel opens at all, and one
/// that can only say "no" is one nobody can tell apart from a build mistake.
@Sendable func peerSatisfies(_ fd: Int32, _ requirement: String) -> (Bool, String) {
    guard var token = peerToken(fd) else {
        return (false, "연결한 프로세스의 감사 토큰을 얻지 못했습니다")
    }
    let data = withUnsafeBytes(of: &token) { Data($0) } as CFData
    var code: SecCode?
    let copied = SecCodeCopyGuestWithAttributes(
        nil, [kSecGuestAttributeAudit: data] as CFDictionary, [], &code)
    guard copied == errSecSuccess, let code else {
        return (false, "연결한 프로세스의 코드 정보를 얻지 못했습니다 (OSStatus \(copied))")
    }
    var req: SecRequirement?
    guard SecRequirementCreateWithString(requirement as CFString, [], &req)
            == errSecSuccess, let req else {
        return (false, "requirement 문자열이 잘못되었습니다")
    }
    let status = SecCodeCheckValidity(code, [], req)
    if status == errSecSuccess { return (true, "ok") }
    return (false, "서명 요구 조건을 만족하지 않습니다 (OSStatus \(status), "
                   + "identifier \(peerIdentifier(code)))")
}

/// The peer's signing identifier, for a refusal message. Diagnostics only.
@Sendable func peerIdentifier(_ code: SecCode) -> String {
    var staticCode: SecStaticCode?
    guard SecCodeCopyStaticCode(code, [], &staticCode) == errSecSuccess,
          let staticCode else { return "unknown" }
    var info: CFDictionary?
    guard SecCodeCopySigningInformation(
            staticCode, SecCSFlags(rawValue: kSecCSSigningInformation), &info)
            == errSecSuccess, let dict = info as? [String: Any] else { return "unsigned" }
    return (dict["identifier"] as? String) ?? "unsigned"
}

func readJSONLine(_ fd: Int32, _ buffer: inout Data) -> [String: Any]? {
    while true {
        if let nl = buffer.firstIndex(of: 0x0A) {
            let line = buffer[buffer.startIndex..<nl]
            buffer = buffer[buffer.index(after: nl)...]
            return (try? JSONSerialization.jsonObject(with: line)) as? [String: Any]
        }
        if buffer.count > 8 * 1024 * 1024 { return nil }     // frame size limit
        var chunk = [UInt8](repeating: 0, count: 65536)
        let n = read(fd, &chunk, chunk.count)
        if n <= 0 { return nil }
        buffer.append(contentsOf: chunk[0..<n])
    }
}

func writeJSONLine(_ fd: Int32, _ obj: [String: Any]) {
    guard var d = try? JSONSerialization.data(withJSONObject: obj) else { return }
    d.append(0x0A)
    // One `write()` can be partial. Without the loop a long frame — a full
    // accessibility tree, or a model's answer — is silently cut into invalid
    // JSON, and the reader takes the remainder as the start of the next one:
    // the protocol desyncs and every later reply is wrong (peer request).
    var sent = 0
    d.withUnsafeBytes { raw in
        while sent < d.count {
            let n = write(fd, raw.baseAddress!.advanced(by: sent), d.count - sent)
            if n <= 0 {
                if errno == EINTR { continue }
                return                      // the far end is gone
            }
            sent += n
        }
    }
}

// MARK: - Environment

// HAEJO_TASK/HAEJO_TASK_PARENT carry only a task ID that haejo/task.py validates
// before any screen access; without them `HAEJO_TASK=<id> haejo …` (the form
// the skill teaches) silently ran unbound through the signed launcher.
// HAEJO_LEASE_WAIT_SECONDS is a number haejo/helper.py validates (1...120).
let allowedEnv = ["HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
                  "SSL_CERT_FILE", "TERM", "BW_SESSION", "HAEJO_TASK", "HAEJO_TASK_PARENT",
                  "HAEJO_LEASE_WAIT_SECONDS"]
var env: [String: String] = [:]
let inherited = ProcessInfo.processInfo.environment
for key in allowedEnv { if let v = inherited[key] { env[key] = v } }
env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
env["HAEJO_LAUNCHER"] = "1"

// A private per-run socket inside a 0700 directory we just created: an attacker
// cannot pre-bind a path they cannot predict or enter, which closes the
// fake-server substitution a fixed /tmp name allowed.
var template = Array("/tmp/haejo.XXXXXXXX".utf8CString)
guard let dirC = mkdtemp(&template) else {
    FileHandle.standardError.write(Data("haejo: 임시 디렉터리 생성 실패\n".utf8)); exit(1)
}
let runDir = String(cString: dirC)
let rendezvousPath = runDir + "/rendezvous.sock"
// Not `defer`: a top-level defer never runs, because every way out of this
// script is exit(), and each invocation left one /tmp/haejo.* directory behind
// (7,611 of them in four days, 2026-11-08). atexit covers every exit() path.
atexit { unlink(rendezvousPath); rmdir(runDir) }

// MARK: - Helper
//
// The helper is opened through LaunchServices, not posix_spawn, and the reason
// is TCC. A screen-recording grant is not checked against the process that
// calls for it but against the identity its execution is attributed to, and a
// spawned child is attributed to whoever spawned it — here, the terminal
// session, which holds no grant. Measured on this machine with the same signed
// binary three ways (`launchctl procinfo`, 2026-09-21):
//
//   from a shell       responsible path = /usr/libexec/sshd-keygen-wrapper
//   posix_spawned      responsible path = /usr/libexec/sshd-keygen-wrapper
//   LaunchServices     responsible path = .../Haejo Helper.app/.../HaejoHelper
//
// Only the third is the helper's own identity, and only the third can use the
// grant the user ticked against "Haejo Helper". Accessibility was never affected,
// which is why this went unnoticed: the two services do not attribute alike.
//
// What LaunchServices takes away is the parent-child relationship: no inherited
// descriptors, no ppid, no exit status. So the rendezvous is inverted. THIS
// process binds and listens first, and the helper connects back to a path only
// it was told. Binding before launching is what closes the substitution window
// a "wait for the helper's socket to appear" rendezvous leaves open — under the
// old direction a same-user process could bind that path first and answer in
// the helper's place, and only the peer check stood between us and it.

var helperRunning: NSRunningApplication?
/// Entered while LaunchServices is opening the helper and `helperRunning` is not known yet.
let helperOpening = DispatchGroup()

/// The listening end of the rendezvous, bound before anything is launched.
@Sendable func openRendezvous() -> Int32? {
    let listener = socket(AF_UNIX, SOCK_STREAM, 0)
    guard listener >= 0, var addr = fillAddr(rendezvousPath) else { return nil }
    let size = socklen_t(MemoryLayout<sockaddr_un>.size)
    let bound = withUnsafePointer(to: &addr) { p in
        p.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(listener, $0, size) }
    }
    guard bound == 0, listen(listener, 1) == 0 else { close(listener); return nil }
    chmod(rendezvousPath, 0o600)
    return listener
}

/// Accept one connection, or give up. A blocking accept() would wait forever
/// for a helper that never started, and LaunchServices reports no exit status
/// we could have waited on instead.
@Sendable func acceptWithin(_ listener: Int32, seconds: Double) -> Int32? {
    var pfd = pollfd(fd: listener, events: Int16(POLLIN), revents: 0)
    let deadline = ProcessInfo.processInfo.systemUptime + seconds
    while ProcessInfo.processInfo.systemUptime < deadline {
        let remaining = deadline - ProcessInfo.processInfo.systemUptime
        let rc = poll(&pfd, 1, Int32(max(1, min(1000, remaining * 1000))))
        if rc < 0 { if errno == EINTR { continue }; return nil }
        if rc == 0 { continue }
        let conn = accept(listener, nil, nil)
        if conn >= 0 { return conn }
        if errno == EINTR || errno == ECONNABORTED { continue }
        return nil
    }
    return nil
}

/// Open the helper through LaunchServices and wait for the instance it made.
///
/// `createsNewApplicationInstance` is what makes this OUR helper rather than
/// one somebody else left running, and `allowsRunningApplicationSubstitution`
/// off refuses the substitution outright instead of quietly handing back a
/// stranger. `activates` stays off because the whole point of this project is
/// that the user's focus is not ours to take.
@Sendable func launchHelper() -> NSRunningApplication? {
    var isDir: ObjCBool = false
    guard FileManager.default.fileExists(atPath: helperApp.path, isDirectory: &isDir),
          isDir.boolValue else { return nil }
    let configuration = NSWorkspace.OpenConfiguration()
    configuration.activates = false
    configuration.addsToRecentItems = false
    configuration.createsNewApplicationInstance = true
    configuration.allowsRunningApplicationSubstitution = false
    configuration.arguments = ["--connect", rendezvousPath]
    // Only an admitted tab watch adds its own four words, after the connect.
    if let liveTabWatch { configuration.arguments += HaejoLiveTabWatch.helperArguments(liveTabWatch) }
    configuration.environment = env

    let done = DispatchSemaphore(value: 0)
    var started: NSRunningApplication?
    NSWorkspace.shared.openApplication(at: helperApp, configuration: configuration) {
        app, _ in started = app; done.signal()
    }
    return done.wait(timeout: .now() + 10) == .success ? started : nil
}

/// Is the process on the other end the helper we just launched?
///
/// Two questions. The code requirement says it is our signed helper; the pid
/// says it is the instance LaunchServices made for us and not some other copy
/// that found the path. Neither alone is enough — a pid can be reused, and
/// "our signed helper" does not by itself mean "the one we asked for" — which
/// is also why the lifetime below is held through `NSRunningApplication` rather
/// than by remembering a number.
///
/// A same-audit-session check stood here too, and was wrong: measured on
/// 2026-09-21, an ssh-side launcher had asid 100228 and the helper
/// LaunchServices started for it had 100018, the console session. Driving the
/// screen from a remote shell is a thing this project is for, and the helper
/// has to be in the session that owns the screen, so those two sessions differ
/// by design and equality could never have held.
@Sendable func rendezvousAccepted(_ fd: Int32, expecting app: NSRunningApplication) -> String? {
    guard let token = peerToken(fd) else { return "연결한 프로세스를 확인하지 못했습니다" }
    let (signed, why) = peerSatisfies(fd, helperRequirement)
    guard signed else { return "연결한 프로세스가 서명된 도우미가 아닙니다 — " + why }
    // audit_token_t is eight words: [auid, euid, egid, ruid, rgid, pid, asid,
    // pidversion]. Swift cannot see libbsm's accessor macros, so the pid is
    // read by position.
    guard pid_t(bitPattern: token.val.5) == app.processIdentifier else {
        return "연결한 프로세스가 우리가 시작한 인스턴스가 아닙니다"
    }
    return nil
}

/// Launch, then take the one connection that answers. Returns the authenticated
/// descriptor, or nil with the reason already written to stderr.
@Sendable func startHelper() -> Int32? {
    guard let listener = openRendezvous() else {
        FileHandle.standardError.write(Data("haejo: 랑데부 소켓을 열지 못했습니다\n".utf8))
        return nil
    }
    defer { close(listener) }
    helperOpening.enter()
    let opened = launchHelper()
    helperRunning = opened
    helperOpening.leave()
    guard let app = opened else {
        FileHandle.standardError.write(Data(
            "haejo: \(helperApp.path) 을 열지 못했습니다\n".utf8))
        return nil
    }
    guard let conn = acceptWithin(listener, seconds: 20) else {
        app.forceTerminate()
        helperRunning = nil
        FileHandle.standardError.write(Data("haejo: 도우미가 연결해 오지 않았습니다\n".utf8))
        return nil
    }
    if let why = rendezvousAccepted(conn, expecting: app) {
        close(conn)
        // A helper that connected and then left says so by having no code
        // object left to check. Reporting that as "not our helper" sent the
        // reader looking for a signing problem that was not there — and the
        // helper's own account of why it left is in the unified log, because
        // LaunchServices gave it no stderr to write on.
        let vanished = app.isTerminated
        app.forceTerminate()
        helperRunning = nil
        FileHandle.standardError.write(Data((vanished
            ? "haejo: 도우미가 연결 직후 종료했습니다 — 이유는 다음에서 확인하세요:\n"
              + "    log show --last 2m --predicate 'subsystem == \"open330.haejo\"'\n"
            : "haejo: \(why)\n").utf8))
        return nil
    }
    return conn
}

// Opt-in only. No helper mode setting reaches Python or screen data.
var effectiveHelperMode = "per_command"
var requestedHelperMode = "per_command"
var helperStartError = "helper_unavailable"
@Sendable func startSelectedHelper() -> Int32? {
    let settings = HaejoRuntimeStatus.helperSettings(HaejoRuntimeStatus.preferences(),environment:inherited)
    let mode = settings.mode
    requestedHelperMode = mode
    guard mode == "warm" else { return startHelper() }
    guard let key = HaejoMode.buildKey(helperApp.appendingPathComponent("Contents/MacOS/HaejoHelper")) else {
        modeDiagnostic(mode,"per_command","missing_build"); return startHelper()
    }
    helperStartError = "helper_unavailable"
    let attempt = acquireModeConnection(key,idleSeconds:settings.idleSeconds,cancelled:{
        var channel = pollfd(fd:relayEnd,events:0,revents:0)
        _ = poll(&channel,1,0)
        // Do not poll global key state here: only the existing helper owns
        // task interruption. Waiting adds no Input Monitoring requirement.
        return channel.revents & Int16(POLLHUP | POLLERR | POLLNVAL) != 0
    })
    switch attempt {
    case .ready(let fd,let actual):
        effectiveHelperMode = actual; modeDiagnostic(mode,actual, pid:peerToken(fd).map { Int($0.val.5) }); return fd
    case .busy:
        helperStartError = "helper_busy"
        modeDiagnostic(mode,"busy","driving_lease_wait_timeout"); return nil
    case .cancelled:
        helperStartError = "aborted_by_user"
        modeDiagnostic(mode,"cancelled","lease_wait_cancelled"); return nil
    case .unavailable(let reason):
        modeDiagnostic(mode,"per_command",reason); return startHelper()
    }
}

// A live directive has its own run: one per-command helper (never warm), a
// launcher-owned copy of the menu's pipes, the live allowlist, and no ask.
if let liveDirective {
    env = HaejoLive.environment(inherited)
    let code = HaejoLive.run(liveDirective, python: python.path, environment: env,
                             connect: { startHelper() },
                             helperPeer: { fd in
                                 peerToken(fd).map { ["pid": Int($0.val.5), "pid_version": Int($0.val.7)] as [String: Any] }
                             })
    // Ended while the helper was still being opened: wait briefly to learn
    // which one it is, or it would stay until its own rendezvous times out.
    // Short, because the menu kills this launcher two seconds after a stop.
    let openingEnds = ProcessInfo.processInfo.systemUptime + 1
    while helperOpening.wait(timeout: .now()) == .timedOut, ProcessInfo.processInfo.systemUptime < openingEnds {
        _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
    }
    if let app = helperRunning, !app.isTerminated {
        app.terminate()
        let deadline = ProcessInfo.processInfo.systemUptime + 2
        while !app.isTerminated && ProcessInfo.processInfo.systemUptime < deadline {
            _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
        }
        if !app.isTerminated { app.forceTerminate() }
    }
    exit(code)
}

// A tab watch: one per-command helper started with the watch's arguments, a
// one-byte relay, then the helper is ended. A stop or the hard lifetime ends
// the wait even while the helper is still starting; exit() runs the atexit
// cleanup of the rendezvous directory.
if liveTabWatch != nil {
    env = HaejoLive.environment(inherited)
    let stopped = HaejoLiveTabWatch.Flag()
    let finished = HaejoLiveTabWatch.Flag()
    let limits = HaejoLiveTabWatch.Limits()
    final class Outcome: @unchecked Sendable { var code: Int32 = 75 }
    let outcome = Outcome()
    Thread {
        outcome.code = HaejoLiveTabWatch.run(connect: { startHelper() }, stopped: stopped, limits: limits)
        finished.set()
    }.start()
    let hardEnd = ProcessInfo.processInfo.systemUptime + limits.lifetime + 1
    var stopSeen: Double?
    while !finished.isSet {
        let now = ProcessInfo.processInfo.systemUptime
        if now >= hardEnd { break }
        if stopped.isSet {
            if stopSeen == nil { stopSeen = now }
            if let seen = stopSeen, now - seen >= 1 { break }
        }
        _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
    }
    let code: Int32 = finished.isSet ? outcome.code : 75
    if let app = helperRunning, !app.isTerminated {
        app.terminate()
        let deadline = ProcessInfo.processInfo.systemUptime + 2
        while !app.isTerminated && ProcessInfo.processInfo.systemUptime < deadline {
            _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
        }
        if !app.isTerminated { app.forceTerminate() }
    }
    exit(code)
}

// MARK: - Child on an inherited socket

var pair: [Int32] = [0, 0]
guard socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0 else {
    FileHandle.standardError.write(Data("haejo: 채널 생성 실패\n".utf8)); exit(1)
}
let relayEnd = pair[0], childEnd = pair[1]
// A model deadline deliberately closes the child channel. A late reply must
// fail its write, not kill this launcher with SIGPIPE before child cleanup.
var relayNoSigPipe: Int32 = 1
guard setsockopt(relayEnd, SOL_SOCKET, SO_NOSIGPIPE, &relayNoSigPipe,
                 socklen_t(MemoryLayout<Int32>.size)) == 0 else {
    FileHandle.standardError.write(Data("haejo: 채널 종료 처리 설정 실패\n".utf8)); exit(1)
}
// CLOEXEC on both ends: without it the relay end leaks into the helper we spawn
// later, and any exec inherits a channel that was authenticated for someone else.
_ = fcntl(relayEnd, F_SETFD, FD_CLOEXEC)
_ = fcntl(childEnd, F_SETFD, FD_CLOEXEC)

env["HAEJO_HELPER_FD"] = "3"

var actions: posix_spawn_file_actions_t?
posix_spawn_file_actions_init(&actions)
// Order matters: file actions run in sequence. Closing the relay end AFTER the
// dup2 closed the descriptor we had just created, because socketpair often
// hands back 3 and 4 — so the relay end IS fd 3 until we close it.
// Order matters: actions run in sequence, and socketpair often hands back 3 and
// 4, so the relay end IS fd 3 until closed. dup2 also clears CLOEXEC on the new
// descriptor, which is what lets fd 3 survive into the child — and only fd 3:
// the original childEnd is closed so the child holds exactly one copy.
posix_spawn_file_actions_addclose(&actions, relayEnd)
posix_spawn_file_actions_adddup2(&actions, childEnd, 3)
posix_spawn_file_actions_addclose(&actions, childEnd)

// -I (isolated): without it `python -m` puts the CALLER's working directory
// first on sys.path, so a fixed module would not be fixed code.
let childArgs = [python.path, "-I", "-B", "-m", "haejo.cli"] + Array(CommandLine.arguments.dropFirst())
var cArgs = childArgs.map { strdup($0) } + [nil]
var cEnv = env.map { strdup("\($0.key)=\($0.value)") } + [nil]
var childPID: pid_t = 0
let spawned = posix_spawn(&childPID, python.path, &actions, nil, &cArgs, &cEnv)
posix_spawn_file_actions_destroy(&actions)
cArgs.forEach { free($0) }; cEnv.forEach { free($0) }
close(childEnd)
guard spawned == 0 else {
    FileHandle.standardError.write(Data("haejo: 실행 실패\n".utf8)); exit(1)
}

// MARK: - Asking a model, out here
//
// Run OUR python, with OUR environment, so the provider table and the account
// routing live in one place instead of being restated in Swift. The asking
// process gets no helper channel and no fd 3: it sees a prompt and returns
// text, and cannot touch the screen whatever the prompt says.

@Sendable func modelTimeout(_ raw: Any?) -> Double? {
    guard let raw else { return 420 }
    guard let number = raw as? NSNumber,
          CFGetTypeID(number) != CFBooleanGetTypeID(),
          number.doubleValue.isFinite, number.doubleValue > 0,
          number.doubleValue <= 420 else { return nil }
    return number.doubleValue
}

enum ModelProcessError: Error { case timeout, ioFailure, outputLimit, cancelled }

/// How long the wrapper gets, after a cooperative SIGUSR1 cancel, to stop its
/// owned CLI group and return its observed-usage envelope before SIGTERM/KILL.
let modelCancelGrace: Double = 2.0
let modelCleanupGroup = DispatchGroup()

// Bound stdin, stdout (including inherited pipe writers), and process waiting.
// Ask our Python wrapper to unwind its CLI runners before forced termination.
// Cleanup stays off the relay thread. Noncooperative/detached descendants and
// remote inference are not guaranteed cancelled by this outer watchdog.
@Sendable func boundedModelProcess(_ proc: Process, prompt: String, timeout: Double,
                                   cancelled: () -> Bool = { false }) throws -> Data {
    let deadline = ProcessInfo.processInfo.systemUptime + timeout
    // Host cancellation asks the wrapper (SIGUSR1) to stop its owned CLI group
    // and report what it observed; the grace is bounded and never extends the
    // request deadline. Remote generation is not claimed stopped.
    var cancelSignalled = false
    var cancelDeadline = Double.infinity
    let input = Pipe(), output = Pipe()
    proc.standardInput = input
    proc.standardOutput = output
    // Register before launch, so shutdown cannot miss an active watchdog that
    // has not reached its cleanup defer yet.
    modelCleanupGroup.enter()
    do { try proc.run() }
    catch { modelCleanupGroup.leave(); throw error }
    let inputFD = input.fileHandleForWriting.fileDescriptor
    let outputFD = output.fileHandleForReading.fileDescriptor
    var inputOpen = true
    defer {
        if inputOpen { try? input.fileHandleForWriting.close() }
        try? output.fileHandleForReading.close()
        if proc.isRunning { kill(proc.processIdentifier, SIGTERM) }
        // A short grace allows the wrapper to kill/reap its own CLI group.
        // A hung wrapper still gets killed; relay responses retain their deadline.
        DispatchQueue.global().async {
            defer { modelCleanupGroup.leave() }
            let cleanupDeadline = ProcessInfo.processInfo.systemUptime + 0.75
            while proc.isRunning && ProcessInfo.processInfo.systemUptime < cleanupDeadline {
                usleep(10_000)
            }
            if proc.isRunning { kill(proc.processIdentifier, SIGKILL) }
            proc.waitUntilExit()
        }
    }
    let inputFlags = fcntl(inputFD, F_GETFL), outputFlags = fcntl(outputFD, F_GETFL)
    guard inputFlags >= 0, outputFlags >= 0,
          fcntl(inputFD, F_SETFL, inputFlags | O_NONBLOCK) >= 0,
          fcntl(outputFD, F_SETFL, outputFlags | O_NONBLOCK) >= 0,
          fcntl(inputFD, F_SETNOSIGPIPE, 1) >= 0 else { throw ModelProcessError.ioFailure }
    let bytes = Array(prompt.utf8)
    var sent = 0, result = Data()
    var outputEnded = false
    while true {
        let now = ProcessInfo.processInfo.systemUptime
        let remaining = deadline - now
        if !cancelSignalled && cancelled() {
            cancelSignalled = true
            cancelDeadline = min(deadline, now + modelCancelGrace)
            if proc.isRunning { kill(proc.processIdentifier, SIGUSR1) }
        }
        if cancelSignalled && now >= cancelDeadline { throw ModelProcessError.cancelled }
        if remaining <= 0 { throw ModelProcessError.timeout }
        if inputOpen && sent == bytes.count {
            try input.fileHandleForWriting.close()
            inputOpen = false
        }
        if outputEnded && !proc.isRunning {
            // A wrapper that died to the cancel signal itself (before its
            // handler existed) returns no envelope: report the cancellation.
            if cancelSignalled && proc.terminationReason == .uncaughtSignal { throw ModelProcessError.cancelled }
            return result
        }
        var fds = [pollfd(fd: outputEnded ? -1 : outputFD, events: Int16(POLLIN), revents: 0),
                   pollfd(fd: inputOpen ? inputFD : -1, events: Int16(POLLOUT), revents: 0)]
        let ready = poll(&fds, nfds_t(fds.count), Int32(max(1, min(50, remaining * 1000))))
        if ready < 0 {
            if errno == EINTR { continue }
            throw ModelProcessError.ioFailure
        }
        if inputOpen && fds[1].revents != 0 {
            let written = bytes.withUnsafeBytes { raw in
                Darwin.write(inputFD, raw.baseAddress!.advanced(by: sent), bytes.count - sent)
            }
            if written > 0 { sent += written }
            else if written < 0 && errno != EAGAIN && errno != EINTR { throw ModelProcessError.ioFailure }
        }
        if !outputEnded && fds[0].revents != 0 {
            var buffer = [UInt8](repeating: 0, count: 65536)
            let count = Darwin.read(outputFD, &buffer, buffer.count)
            if count == 0 { outputEnded = true }
            else if count > 0 {
                result.append(contentsOf: buffer.prefix(count))
                if result.count > 4 * 1024 * 1024 { throw ModelProcessError.outputLimit }
            } else if errno != EAGAIN && errno != EINTR { throw ModelProcessError.ioFailure }
        }
    }
}

func askModel(_ prompt: String, _ wantJSON: Bool, _ provider: String,
              timeout: Double = 420, image: [String: Any]? = nil, model: String? = nil,
              cancelled: () -> Bool = { false }) throws -> [String: Any]? {
    let proc = Process()
    proc.executableURL = python
    proc.arguments = ["-I", "-B", "-m", "haejo.ask_provider", "--result-envelope", "--timeout", String(timeout)]
        + (wantJSON ? ["--json"] : [])
        + (provider == "auto" ? [] : ["--provider", provider])
    proc.currentDirectoryURL = root
    proc.environment = ProcessInfo.processInfo.environment
    proc.standardError = FileHandle.standardError
    var input = prompt
    if let image {
        proc.arguments! += ["--image-envelope"]
        let body: [String: Any] = ["prompt": prompt, "image": image, "model": model as Any? ?? NSNull()]
        let encoded = try JSONSerialization.data(withJSONObject: body)
        guard let text = String(data: encoded, encoding: .utf8) else { throw ModelProcessError.ioFailure }
        input = text
    }
    let data = try boundedModelProcess(proc, prompt: input, timeout: timeout, cancelled: cancelled)
    if proc.terminationStatus == 124 { throw ModelProcessError.timeout }
    guard proc.terminationStatus == 0 else { return nil }
    guard let result = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          result["requested_provider"] as? String == provider,
          let requestID = result["request_id"] as? String, !requestID.isEmpty,
          let status = result["status"] as? String, ["ok", "error", "timeout", "cancelled"].contains(status) else {
        throw ModelProcessError.ioFailure
    }
    if status == "ok" {
        guard let text = result["text"] as? String, !text.isEmpty,
              result["error"] is NSNull else { throw ModelProcessError.ioFailure }
    } else {
        guard result["text"] is NSNull, result["error"] is [String: Any] else {
            throw ModelProcessError.ioFailure
        }
    }
    return result
}


/// One relayed ask, answered with exactly one reply on `relayEnd`. While the
/// model runs, this thread alone keeps reading the child's end into the same
/// buffer; only leading ask_cancel frames are consumed, anything else stays
/// queued, unread, for the relay loop.
@Sendable func relayAsk(_ msg: [String: Any], timeout: Double, fromChild: inout Data) {
    let prompt = msg["prompt"] as! String
    let cancelID = msg["cancel_id"] as? String
    // Two independent signals. The requester leaving (EOF/HUP, or the
    // launcher seeing its child exit) always cancels, with or without a
    // cancel_id. Optional ask_cancel frames are consumed only while they are
    // the leading frames; anything else stays queued for the relay loop.
    var cancelRequested = false, probeFrames = cancelID != nil
    func childCancelled() -> Bool {
        if cancelRequested { return true }
        if launcherClientExited.isSet { cancelRequested = true; return true }
        var channel = pollfd(fd: relayEnd, events: Int16(POLLIN), revents: 0)
        guard poll(&channel, 1, 0) > 0 else { return false }
        if channel.revents & Int16(POLLHUP | POLLERR | POLLNVAL) != 0 {
            // The requester is gone; nobody can accept this answer.
            cancelRequested = true; return true
        }
        guard channel.revents & Int16(POLLIN) != 0 else { return false }
        if !probeFrames {
            // Detect EOF without consuming a frame the relay loop still owns.
            var byte: UInt8 = 0
            if recv(relayEnd, &byte, 1, MSG_PEEK | MSG_DONTWAIT) == 0 { cancelRequested = true; return true }
            return false
        }
        var chunk = [UInt8](repeating: 0, count: 65536)
        let n = read(relayEnd, &chunk, chunk.count)
        if n > 0 { fromChild.append(contentsOf: chunk[0..<n]) }
        else if n == 0 { cancelRequested = true; return true }
        while let nl = fromChild.firstIndex(of: 0x0A) {
            let line = fromChild[fromChild.startIndex..<nl]
            guard let frame = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any],
                  askCancelFrameIsValid(frame) else {
                probeFrames = false; break
            }
            fromChild = fromChild[fromChild.index(after: nl)...]
            if frame["cancel_id"] as? String == cancelID { cancelRequested = true; return true }
        }
        if fromChild.count > 8 * 1024 * 1024 { probeFrames = false }
        return false
    }
    let wantJSON = (msg["json"] as? Bool) ?? false
    let provider = (msg["provider"] as? String) ?? "auto"
    do {
        if let result = try askModel(prompt, wantJSON, provider, timeout: timeout,
            image: msg["image"] as? [String: Any], model: msg["model"] as? String,
            cancelled: { childCancelled() || helperStopWatch.isStopped }) {
            if result["status"] as? String == "ok" {
                writeJSONLine(relayEnd, ["type": "answer", "text": result["text"]!,
                                        "provider_result_v1": result])
            } else {
                let status = result["status"] as? String
                writeJSONLine(relayEnd, ["type": "error",
                    "error": status == "timeout" ? "model_timeout"
                        : status == "cancelled" ? "model_cancelled" : "no_answer",
                    "effect": "not_started", "provider_result_v1": result])
            }
        } else {
            writeJSONLine(relayEnd, ["type": "error", "error": "no_answer",
                                     "effect": "not_started"])
        }
    } catch {
        let failure = error as? ModelProcessError
        writeJSONLine(relayEnd, ["type": "error",
                                 "error": failure == .timeout ? "model_timeout"
                                    : failure == .cancelled ? "model_cancelled" : "no_answer",
                                 "effect": "not_started"])
    }
}

@Sendable func askCancelFrameIsValid(_ frame: [String: Any]) -> Bool {
    frame["type"] as? String == "ask_cancel" && Set(frame.keys) == Set(["type", "cancel_id"])
        && frame["cancel_id"].map(askCancelIDIsValid) == true
}

/// The person's Stop (Esc or the indicator) for this run's own helper.
///
/// The helper publishes its run status as a distributed notification. Only a
/// status from the exact helper process on this run's authenticated
/// connection (audit-token PID, same uid), active and stopped, counts; it is
/// sticky for the run because the helper's stop is. Distributed
/// notifications are unauthenticated, so this can only ever stop work early:
/// it never authorizes input, never resets anything, and stops only this
/// launcher's own in-flight provider through the request cancel lifecycle.
final class HelperStopWatch: @unchecked Sendable {
    private let lock = NSLock()
    private var pid: pid_t = 0
    private var stopped = false
    func bind(_ helper: pid_t) {
        lock.lock(); defer { lock.unlock() }
        if pid != helper { pid = helper; stopped = false }
    }
    func observe(_ info: [AnyHashable: Any]) {
        guard let run = HaejoRuntimeStatus.Run(info), run.active, run.stopped else { return }
        lock.lock(); defer { lock.unlock() }
        if pid > 0 && run.pid == pid { stopped = true }
    }
    var isStopped: Bool {
        lock.lock(); defer { lock.unlock() }
        return stopped
    }
}
let helperStopWatch = HelperStopWatch()

/// Set once the launcher has reaped its child: no reply can be read any more,
/// so an in-flight ask is cancelled even if a queued frame hides the EOF.
final class StickyFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false
    func set() { lock.lock(); value = true; lock.unlock() }
    var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
}
let launcherClientExited = StickyFlag()
let helperStopObserverStarted = NSLock()
nonisolated(unsafe) var helperStopObserverRunning = false

/// Distributed notifications reach a command-line process only on its main
/// run loop, so the observer is registered there; the launcher's main thread
/// services it while it waits for the child (see the wait loop below).
/// `name` is injectable only so tests observe a private channel and never
/// show a fake run in the person's Haejo menu.
func startHelperStopObserver(_ name: Notification.Name = HaejoRuntimeStatus.status) {
    helperStopObserverStarted.lock(); defer { helperStopObserverStarted.unlock() }
    guard !helperStopObserverRunning else { return }
    helperStopObserverRunning = true
    DispatchQueue.main.async {
        let token = DistributedNotificationCenter.default().addObserver(forName: name, object: nil, queue: nil) { note in
            helperStopWatch.observe(note.userInfo ?? [:])
        }
        _ = Unmanaged.passRetained(token as AnyObject)   // for the life of this run
    }
}

/// Wait for the child while servicing the main run loop (status observer).
func waitForChildServicingMainRunLoop(_ pid: pid_t) -> Int32 {
    var status: Int32 = 0
    while true {
        let done = waitpid(pid, &status, WNOHANG)
        if done == pid { return status }
        if done < 0 && errno != EINTR { return status }
        _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
    }
}

// MARK: - Relay
//
// Runs only while the child asks for it. The helper is started lazily, so a
// command that never touches the screen never starts a privileged process.

let relayQueue = DispatchQueue(label: "haejo.relay")
relayQueue.async {
    var fromChild = Data(), fromHelper = Data()
    var helperFD: Int32 = -1
    // Once the helper connection drops, it stays dropped for this run.
    var helperGone = false
    while let msg = readJSONLine(relayEnd, &fromChild) {
        if let why = vetted(msg) {
            // Nothing was forwarded, so nothing happened — and the Python side
            // reads `effect` to decide whether re-running or undoing is even
            // allowed. A refusal without it is read as "may have happened",
            // which is the most cautious reading of the least dangerous case
            // (peer review).
            writeJSONLine(relayEnd, ["type": "error", "error": "rejected_by_launcher",
                                     "effect": "not_started", "detail": why])
            continue
        }
        if msg["type"] as? String == "ask_cancel" {
            // The request it named has already been answered. Never reply:
            // the child reads exactly one reply per request it sent.
            continue
        }
        if msg["type"] as? String == "ask" {
            relayAsk(msg, timeout: modelTimeout(msg["timeout_seconds"])!, fromChild: &fromChild)
            continue
        }
        if msg["type"] as? String == "task_release",
           HaejoScopeLease.note(HaejoScopeLease.frontScope)?["task"] as? String != msg["task_id"] as? String {
            // This task holds no front to give back: no helper is started for it.
            writeJSONLine(relayEnd, ["type": "task_released", "front_returned": false])
            continue
        }
        if helperGone {
            writeJSONLine(relayEnd, ["type": "error", "error": "helper_unavailable",
                                     "effect": "not_started",
                                     "detail": "도우미 연결이 끊어진 실행입니다 — "
                                               + "다시 실행해 주세요"])
            continue
        }
        if helperFD < 0 {
            // Starting the helper and authenticating it are now one step: the
            // connection IS the launch result, so there is no second phase in
            // which we could have a running helper and no way to reach it.
            guard let fd = startSelectedHelper() else {
                writeJSONLine(relayEnd, ["type": "error", "error": helperStartError,
                                         "effect": "not_started",
                                         "retryable": helperStartError == "helper_busy",
                                         "detail": helperStartError == "helper_busy"
                                            ? "다른 작업이 도우미를 사용 중입니다. 작업이 끝난 뒤 다시 시도해 주세요."
                                            : (helperStartError == "aborted_by_user" ? "도우미 대기를 취소했습니다" : "도우미를 시작하지 못했습니다")])
                continue
            }
            helperFD = fd
            if let token = peerToken(fd) {
                helperStopWatch.bind(pid_t(token.val.5))
                startHelperStopObserver()
            }
        }
        writeJSONLine(helperFD, msg)
        guard let reply = readJSONLine(helperFD, &fromHelper) else {
            // The message went out and the answer never came back: this one
            // genuinely may have happened.
            //
            // And this run is over for helper traffic. Reconnecting on the next
            // message would hand back a helper with fresh per-connection state
            // — including a cleared abort — so a dropped connection became a
            // way to resurrect a run the user had stopped (peer review). A new
            // run is a new launcher, which is the user's to start.
            close(helperFD)
            helperFD = -1
            helperGone = true
            writeJSONLine(relayEnd, ["type": "error", "error": "helper_unavailable",
                                     "effect": "unknown",
                                     "detail": "도우미 연결이 끊어졌습니다 — "
                                               + "이 실행에서는 다시 연결하지 않습니다"])
            continue
        }
        var forwarded = reply
        if msg["type"] as? String == "ping", reply["type"] as? String == "pong",
           let token = peerToken(helperFD) {
            // OS credentials on the authenticated helper connection, not the
            // child's socket (whose peer is this launcher). Metadata only.
            forwarded["helper_peer"] = ["pid": Int(token.val.5), "pid_version": Int(token.val.7)]
        }
        if requestedHelperMode == "warm" {
            forwarded["helper_transport"] = effectiveHelperMode
        }
        if msg["type"] as? String == "ping", reply["type"] as? String == "pong" {
            // Launcher-owned protocol features, distinct from helper capabilities.
            forwarded["launcher_capabilities"] = ["ask_cancel_v1"]
        }
        writeJSONLine(relayEnd, forwarded)
    }
    if helperFD >= 0 { close(helperFD) }
}

let status = waitForChildServicingMainRunLoop(childPID)
launcherClientExited.set()
// Give already scheduled watchdog cleanup its bounded grace before process exit.
// This affects launcher shutdown, never the model response deadline.
// An ask cancelled by the child's exit needs the wrapper's cooperative grace
// plus the forced cleanup; an idle group returns at once.
_ = modelCleanupGroup.wait(timeout: .now() + modelCancelGrace + 1.5)
// Closing the connection is what ends the helper — it serves one client and
// exits when that client goes away, which is the whole of its lifetime now that
// there is no parent to watch. This is the backstop for a helper that is wedged
// somewhere it cannot notice the close, and it addresses the instance object
// LaunchServices handed us rather than a pid we wrote down.
if let app = helperRunning, !app.isTerminated {
    app.terminate()
    let deadline = ProcessInfo.processInfo.systemUptime + 2
    while !app.isTerminated && ProcessInfo.processInfo.systemUptime < deadline {
        // NSRunningApplication caches time-varying properties until the main
        // run loop turns (AppKit SDK contract). Sleeping here kept a departed
        // helper looking alive for the entire two-second cleanup grace.
        let remaining = deadline - ProcessInfo.processInfo.systemUptime
        if remaining > 0 {
            let tick = min(0.05, remaining)
            let began = ProcessInfo.processInfo.systemUptime
            CFRunLoopRunInMode(CFRunLoopMode.defaultMode, tick, false)
            let rest = min(tick - (ProcessInfo.processInfo.systemUptime - began),
                           deadline - ProcessInfo.processInfo.systemUptime)
            if !app.isTerminated && rest > 0 { usleep(useconds_t(rest * 1_000_000)) }
        }
    }
    if !app.isTerminated { app.forceTerminate() }
}
exit((status & 0x7F) == 0 ? (status >> 8) & 0xFF : 1)

// MARK: - Live directive
//
// Haejo Live v1 (2026-12-16): one spoken directive is one run of this launcher,
// started by the signed menu app with exactly
//
//     haejo live <bundle> <pid> <windowID> <epoch>
//
// and nothing the person said on argv. The boundary this section draws:
//
// - WHO may start it. The direct parent must satisfy `identifier
//   "open330.haejo.app"` under this launcher's own Apple-issued team, and fd
//   0/1 must be anonymous pipes (the menu's private input and output). An
//   unsigned launcher, an unsigned or foreign parent, a terminal, a file or a
//   named FIFO is refused before Python or the helper exists. Only the exact
//   first word `live` enters this path (as only it enters Python's); every
//   other invocation is the ordinary CLI, unchanged.
// - WHAT may cross to the helper. The ordinary vetted() first (unchanged), then
//   this allowlist: ping, observe, release_targets and at most ONE act, always
//   on the pinned bundle and Quartz window, the act being an indexed click or a
//   digits-only set_value carrying the observation's 64-hex binding, and only
//   on the obs_id of the latest COMPLETE observation — never before one, after
//   a release until a new one, or on a stale id. The launcher adds
//   live_epoch/live_pid itself; Python never names them. A helper that does not
//   advertise the live and release capabilities, or answers an observation
//   without the matching live block, never receives an observe or act.
//   The one other act is a `scroll_vertical` (live.scroll_v1 helpers only):
//   it acts solely on a ready area of a dedicated, flagged observation after
//   its own scroll card, and neither path can authorize the other.
// - HOW it ends. The menu's pipes stay with this process: Python gets
//   launcher-owned copies, so this launcher's end — SIGTERM, deadline, a
//   refused frame, or SIGKILL — is EOF to Python, and the helper connection is
//   shut down with it. The menu closing its input revokes helper traffic at
//   once. There is no reconnect and no second act. A stop after input may have
//   been sent is reported to the menu as `unknown`, never `error`. A final
//   whose whole text is one stop word, arriving while Python is still busy
//   with this directive (after an earlier final, or during a preview's helper
//   call), ends the run the same way at once: `stopped`/user_stop before any
//   act, `unknown` after one, nothing if Python's outcome already started out.
//   Revocation never waits for the menu: a frame being written first finishes
//   and the stop's frame follows it.
//
// Nothing here logs or echoes a frame: refusals carry static codes only.
//
// The one cross-directive datum is an optional `reference` (64 lowercase
// hex): only on a located/locate reply and on a partial/final request, as a
// passive display hint. It crosses menu↔Python only — never argv, never the
// helper (vetted() and the gate refuse it), never a confirm.

enum HaejoLive {
    struct Directive: Sendable, Equatable {
        let bundle: String
        let pid: Int32
        let windowID: UInt32
        let epoch: String
    }

    static let menuIdentifier = "open330.haejo.app"
    /// What the helper must advertise before any observe or act reaches it.
    static let requiredHelperCapabilities: Set<String> = ["live.v1", "session.window_scope", "session.release_targets"]
    /// Added to the pong Python sees, so it can refuse an ordinary launcher.
    static let launcherCapability = "live_launcher_v1"
    static let maxMenuFrameBytes = 16 * 1024
    static let maxReplyFrameBytes = 16 * 1024
    static let maxTextBytes = 4096
    static let lifetimeSeconds: Double = 180
    /// After the menu closes its input, helper traffic is already revoked;
    /// this is only how long Python may take to exit on its own.
    static let menuEOFGraceSeconds: Double = 1
    static let killGraceSeconds: Double = 1

    // MARK: Admission

    enum Admission: Equatable { case ordinary, live(Directive), refused }

    static func classify(_ argv: [String]) -> Admission {
        let args = Array(argv.dropFirst())
        // Exactly Python's own test (`arguments[:1] == ['live']`): nothing
        // else reaches the live runtime, so nothing else is inspected here.
        guard args.first == "live" else { return .ordinary }
        guard let directive = directive(args) else { return .refused }
        return .live(directive)
    }

    static func directive(_ args: [String]) -> Directive? {
        guard args.count == 5, args[0] == "live", isBundle(args[1]),
              let pid = decimal(args[2], max: UInt64(Int32.max)),
              let window = decimal(args[3], max: UInt64(UInt32.max)),
              isLowerHex(args[4], count: 32) else { return nil }
        return Directive(bundle: args[1], pid: Int32(pid), windowID: UInt32(window), epoch: args[4])
    }

    // Byte-level checks, not anchored regexes: an ICU `$` also matches before
    // a trailing newline, so "name\n" would pass a pattern that ends in `$`.

    static func isBundle(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        guard (1...255).contains(bytes.count), bytes[0] != 0x2D else { return false }
        return bytes.split(separator: 0x2E, omittingEmptySubsequences: false).allSatisfy { part in
            !part.isEmpty && part.allSatisfy { isASCIIAlnum($0) || $0 == 0x2D }
        }
    }

    /// 1...12 ASCII digits ("0" allowed): a field's current number.
    static func decimalOrZero(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        return (1...12).contains(bytes.count) && bytes.allSatisfy { (0x30...0x39).contains($0) }
    }

    static func isASCIIAlnum(_ byte: UInt8) -> Bool {
        (0x30...0x39).contains(byte) || (0x41...0x5A).contains(byte) || (0x61...0x7A).contains(byte)
    }

    /// A static reason code: ASCII lower snake, 1...64, starting with a letter.
    static func isReason(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        return (1...64).contains(bytes.count) && (0x61...0x7A).contains(bytes[0])
            && bytes.allSatisfy { (0x61...0x7A).contains($0) || (0x30...0x39).contains($0) || $0 == 0x5F }
    }

    /// A whole label safe to show: 1...512 UTF-8 bytes, no control, format
    /// (bidi, zero-width), surrogate, line or paragraph separator.
    static func isDisplayLabel(_ text: String) -> Bool {
        (1...512).contains(text.utf8.count) && !text.unicodeScalars.contains {
            switch $0.properties.generalCategory {
            case .control, .format, .surrogate, .lineSeparator, .paragraphSeparator: return true
            default: return false
            }
        }
    }

    /// "haejo-live-<key>-submit", <key> = [a-z0-9]{1,32}; returns <key>.
    static func submitKey(_ identifier: String) -> String? {
        let prefix = "haejo-live-", suffix = "-submit"
        guard identifier.hasPrefix(prefix), identifier.hasSuffix(suffix) else { return nil }
        let key = identifier.dropFirst(prefix.count).dropLast(suffix.count)
        guard (1...32).contains(key.utf8.count),
              key.utf8.allSatisfy({ (0x61...0x7A).contains($0) || (0x30...0x39).contains($0) }) else { return nil }
        return String(key)
    }

    static func decimal(_ text: String, max: UInt64) -> UInt64? {
        let bytes = Array(text.utf8)
        guard (1...10).contains(bytes.count), bytes[0] != 0x30,
              bytes.allSatisfy({ (0x30...0x39).contains($0) }),
              let value = UInt64(text), value > 0, value <= max else { return nil }
        return value
    }

    static func isLowerHex(_ text: String, count: Int) -> Bool {
        text.utf8.count == count && text.utf8.allSatisfy { (0x30...0x39).contains($0) || (0x61...0x66).contains($0) }
    }

    /// fd is an anonymous pipe end in the expected direction. A named FIFO has
    /// a path anyone with access could open; a tty or file is not the menu.
    static func privatePipeProblem(_ fd: Int32, writing: Bool) -> String? {
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFIFO else { return "live_stdio_not_pipe" }
        let flags = fcntl(fd, F_GETFL)
        guard flags >= 0, flags & O_ACCMODE == (writing ? O_WRONLY : O_RDONLY) else { return "live_stdio_direction" }
        var path = [CChar](repeating: 0, count: Int(MAXPATHLEN))
        guard fcntl(fd, F_GETPATH, &path) == -1 else { return "live_stdio_named" }
        return nil
    }

    static func pipesProblem(input: Int32 = 0, output: Int32 = 1) -> String? {
        privatePipeProblem(input, writing: false) ?? privatePipeProblem(output, writing: true)
    }

    /// The signed menu app under this launcher's own team, or nil when this
    /// launcher has no Apple-issued team signature (then nothing qualifies).
    static func menuRequirement() -> String? {
        HaejoSigning.ownTeam().flatMap { HaejoSigning.requirement(identifier: menuIdentifier, team: $0) }
    }

    /// A process's kernel start time (µs since the epoch): with the pid, a
    /// stable identity that a reused pid cannot repeat.
    static func processStart(_ pid: pid_t) -> UInt64? {
        var info = proc_bsdinfo()
        let size = Int32(MemoryLayout<proc_bsdinfo>.size)
        guard pid > 0, proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) == size else { return nil }
        return info.pbi_start_tvsec &* 1_000_000 &+ info.pbi_start_tvusec
    }

    /// `struct proc_uniqidentifierinfo` (xnu bsd/sys/proc_info_private.h, not in
    /// the SDK): 56 bytes, checked against what the kernel says it wrote.
    private struct ProcessVersions {
        var uuid: (UInt64, UInt64) = (0, 0)
        var unique: UInt64 = 0, parentUnique: UInt64 = 0
        /// New at every fork and every exec.
        var version: Int32 = 0
        /// The parent's `version` when this process was forked.
        var parentVersionAtFork: Int32 = 0
        var reserved: (UInt64, UInt64) = (0, 0)
    }

    /// nil when unreadable or not exactly the known size.
    private static func processVersions(_ pid: pid_t) -> ProcessVersions? {
        let size = MemoryLayout<ProcessVersions>.size
        guard pid > 0, size == 56 else { return nil }
        // Room to spare, so a structure that grew is seen as another size.
        var raw = [UInt8](repeating: 0, count: 256)
        guard proc_pidinfo(pid, 17 /* PROC_PIDUNIQIDENTIFIERINFO */, 0, &raw, Int32(raw.count)) == Int32(size) else { return nil }
        return raw.withUnsafeBytes { $0.loadUnaligned(as: ProcessVersions.self) }
    }

    /// The parent still runs the program that forked us: exec keeps the pid
    /// and the start time, but not the process version. Unreadable refuses.
    private static func parentImageProblem(_ parent: pid_t) -> String? {
        guard let mine = processVersions(getpid()), let theirs = processVersions(parent),
              mine.parentVersionAtFork != 0, theirs.version != 0 else { return "live_parent_unreadable" }
        return mine.parentVersionAtFork == theirs.version ? nil : "live_parent_changed"
    }

    /// Is the DIRECT parent's running code satisfying `requirement`? The
    /// parent's pid, kernel start time and process version are read before
    /// and after the dynamic check: had the parent exited we would have been
    /// reparented, a reused pid has another start time, and a parent that
    /// became another program since it started us has another version, so all
    /// unchanged means the code checked is the program that started us.
    static func parentProblem(requirement: String?) -> String? {
        guard let requirement else { return "live_launcher_unsigned" }
        let parent = getppid()
        guard parent > 1, let started = processStart(parent) else { return "live_parent_missing" }
        if let why = parentImageProblem(parent) { return why }
        var code: SecCode?
        guard SecCodeCopyGuestWithAttributes(nil, [kSecGuestAttributePid: NSNumber(value: parent)] as CFDictionary,
                                             [], &code) == errSecSuccess, let code else { return "live_parent_unreadable" }
        var compiled: SecRequirement?
        guard SecRequirementCreateWithString(requirement as CFString, [], &compiled) == errSecSuccess,
              let compiled else { return "live_requirement_invalid" }
        guard SecCodeCheckValidity(code, [], compiled) == errSecSuccess else { return "live_parent_not_menu" }
        guard getppid() == parent, processStart(parent) == started else { return "live_parent_changed" }
        return parentImageProblem(parent)
    }

    static func admitOrExit(_ argv: [String]) -> Directive? {
        switch classify(argv) {
        case .ordinary: return nil
        case .refused: refuse(64, "live_arguments_refused")
        case .live(let directive):
            guard directive.pid > 1, directive.pid != getpid(), directive.pid != getppid() else {
                refuse(64, "live_arguments_refused")
            }
            if let why = pipesProblem() { refuse(77, why) }
            if let why = parentProblem(requirement: menuRequirement()) { refuse(77, why) }
            // From here on a stop request is caught, not fatal: the temporary
            // rendezvous directory and any helper are cleaned up on the way out.
            guard StopLatch.shared.arm() else { refuse(71, "live_signals_unavailable") }
            return directive
        }
    }

    /// SIGTERM/SIGINT/SIGHUP for a live run, from admission to exit. A plain C
    /// handler writes one byte to a pipe (async-signal-safe, registered
    /// synchronously so no signal is lost); a thread turns it into the run's
    /// abort. Caught handlers reset to default across exec, so Python never
    /// inherits them.
    final class StopLatch: @unchecked Sendable {
        static let shared = StopLatch()
        nonisolated(unsafe) static var signalFD: Int32 = -1
        private let lock = NSLock()
        private var armed = false
        private var fired = false
        private var handler: (@Sendable () -> Void)?

        func arm() -> Bool {
            lock.lock(); defer { lock.unlock() }
            if armed { return true }
            var ends: [Int32] = [0, 0]
            guard pipe(&ends) == 0 else { return false }
            for fd in ends { _ = fcntl(fd, F_SETFD, FD_CLOEXEC) }
            _ = fcntl(ends[1], F_SETFL, O_NONBLOCK)
            StopLatch.signalFD = ends[1]
            let reader = ends[0]
            Thread { [self] in
                var byte: UInt8 = 0
                while true {
                    let count = read(reader, &byte, 1)
                    if count == 1 { fire(); continue }
                    if count < 0 && errno == EINTR { continue }
                    return
                }
            }.start()
            signal(SIGPIPE, SIG_IGN)
            for number in [SIGTERM, SIGINT, SIGHUP] {
                signal(number) { _ in
                    let saved = errno
                    var byte: UInt8 = 1
                    _ = write(HaejoLive.StopLatch.signalFD, &byte, 1)
                    errno = saved
                }
            }
            armed = true
            return true
        }

        var hasFired: Bool { lock.lock(); defer { lock.unlock() }; return fired }

        func fire() {
            lock.lock(); fired = true; let current = handler; lock.unlock()
            current?()
        }

        /// The current run's stop. false: a stop already arrived.
        func register(_ stop: @escaping @Sendable () -> Void) -> Bool {
            lock.lock(); defer { lock.unlock() }
            handler = stop
            return !fired
        }
    }

    static func refuse(_ code: Int32, _ reason: String) -> Never {
        FileHandle.standardError.write(Data("haejo: live refused (\(reason))\n".utf8))
        exit(code)
    }

    /// The child's and helper's environment: locale and identity only. No
    /// task binding, lease wait, vault session or terminal crosses.
    static func environment(_ inherited: [String: String]) -> [String: String] {
        var out: [String: String] = [:]
        for key in ["HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TZ"] {
            if let value = inherited[key] { out[key] = value }
        }
        out["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        out["HAEJO_LAUNCHER"] = "1"
        return out
    }

    // MARK: Helper requests

    enum Decision { case forward([String: Any]), refuse(String) }

    /// A genuine JSON integer in `range`: never a boolean, a fraction, an
    /// integral double or a decimal. The value must be exactly a signed 64-bit
    /// integer: an unsigned one above Int64.max (JSON 2^63 ... 2^64-1) would
    /// wrap in `int64Value` (2^64-1 to -1), so it is refused, never shrunk.
    static func integer(_ raw: Any?, _ range: ClosedRange<Int64>) -> Int64? {
        guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              !CFNumberIsFloatType(number as CFNumber) else { return nil }
        let value = number.int64Value
        guard NSNumber(value: value).isEqual(to: number), range.contains(value) else { return nil }
        return value
    }

    static func isBoolean(_ raw: Any?) -> Bool {
        guard let raw else { return false }
        return CFGetTypeID(raw as CFTypeRef) == CFBooleanGetTypeID()
    }

    /// 1...12 ASCII digits, no leading zero: an amount, never text.
    static func isPositiveDigits(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        return (1...12).contains(bytes.count) && bytes[0] != 0x30 && bytes.allSatisfy { (0x30...0x39).contains($0) }
    }

    static func actionAllowed(_ action: [String: Any]) -> Bool {
        guard let name = action["name"] as? String, integer(action["element_index"], 0...99_999) != nil else { return false }
        switch name {
        case "click":
            return Set(action.keys) == ["name", "element_index"]
        case "set_value":
            guard Set(action.keys) == ["name", "element_index", "value"], let value = action["value"] as? String else { return false }
            return isPositiveDigits(value)
        default:
            return false
        }
    }

    static func numbers(_ raw: Any?) -> [Double]? {
        guard let values = raw as? [Any] else { return nil }
        let out = values.compactMap { value -> Double? in
            guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
                  number.doubleValue.isFinite else { return nil }
            return number.doubleValue
        }
        return out.count == values.count ? out : nil
    }

    static func sameFrame(_ raw: Any?, _ frame: [Double]) -> Bool {
        guard let other = numbers(raw), other.count == 4, frame.count == 4 else { return false }
        return zip(other, frame).allSatisfy { abs($0 - $1) <= 0.5 }
    }

    /// The single observation item with `key == value`, or nil when absent or ambiguous.
    static func unique(_ items: [[String: Any]], _ key: String, _ value: String) -> [String: Any]? {
        let found = items.filter { $0[key] as? String == value }
        return found.count == 1 ? found[0] : nil
    }

    // MARK: Vertical scroll (live.scroll_v1 / live_scroll_v1)
    //
    // One more effect, kept apart from the amount path end to end: a private
    // observe flagged `"live_scroll": true` (top level, stripped before the
    // ordinary vetted() and restored only for a pinned observe once the helper
    // advertised live.scroll_v1) answers with the dedicated shape — complete
    // false, no items, one `scroll` block — and only `scroll_vertical` may act
    // on it. Neither observation kind authorizes the other's action.

    static let helperScrollCapability = "live.scroll_v1"
    static let launcherScrollCapability = "live_scroll_v1"
    static let scrollRefusals: Set<String> = ["none", "ambiguous", "nested", "covered", "unreadable",
                                              "incomplete", "not_front"]
    static let scrollDirections: Set<String> = ["top", "bottom", "up", "down"]
    static let scrollReadyKeys: Set<String> = ["status", "index", "frame", "position", "binding"]
    static let scrollLiveKeys: Set<String> = ["epoch", "pid", "window_id", "window_frame", "complete", "items", "scroll"]
    static let scrollActKeys: Set<String> = ["type", "obs_id", "target", "window_scope_id", "action"]
    static let scrollActionKeys: Set<String> = ["name", "element_index", "to"]

    /// A ready scroll area: integers in thousandths, no screen text.
    struct ScrollArea: Equatable {
        let index: Int64
        let frame: [Double]
        let position: Int64
        let binding: String
    }

    enum ScrollReading: Equatable { case ready(ScrollArea), refused(String) }

    /// The `scroll` block, exactly: {status:ready,index,frame,position,binding}
    /// or {status:<refusal>}. nil when malformed.
    static func scrollReading(_ raw: Any?) -> ScrollReading? {
        guard let block = raw as? [String: Any], let status = block["status"] as? String else { return nil }
        if status != "ready" {
            guard Set(block.keys) == ["status"], scrollRefusals.contains(status) else { return nil }
            return .refused(status)
        }
        guard Set(block.keys) == scrollReadyKeys,
              let index = integer(block["index"], 0...99_999),
              isFrame(block["frame"]), let frame = numbers(block["frame"]),
              let position = integer(block["position"], 0...1000),
              let binding = block["binding"] as? String, isLowerHex(binding, count: 64) else { return nil }
        return .ready(ScrollArea(index: index, frame: frame, position: position, binding: binding))
    }

    /// The one target a direction allows from `from`: top 0, bottom 1000,
    /// up/down ∓/± 100 clamped. nil for an unknown direction, an out-of-range
    /// start, or a no-op (already at that end).
    static func scrollTarget(_ direction: String, from: Int64) -> Int64? {
        guard (0...1000).contains(from) else { return nil }
        let to: Int64
        switch direction {
        case "top": to = 0
        case "bottom": to = 1000
        case "up": to = max(from - 100, 0)
        case "down": to = min(from + 100, 1000)
        default: return nil
        }
        return to == from ? nil : to
    }

    /// Is `to` one legal target from `from` for some direction?
    static func scrollLegal(from: Int64, to: Int64) -> Bool {
        scrollDirections.contains { scrollTarget($0, from: from) == to }
    }

    /// {name:"scroll_vertical", element_index, to}, exactly; to in 0...1000.
    static func scrollAction(_ raw: Any?) -> (index: Int64, to: Int64)? {
        guard let action = raw as? [String: Any], Set(action.keys) == scrollActionKeys,
              action["name"] as? String == "scroll_vertical",
              let index = integer(action["element_index"], 0...99_999),
              let to = integer(action["to"], 0...1000) else { return nil }
        return (index, to)
    }

    /// The person's approval, as the launcher itself witnessed it. Owned by
    /// one run (never global) and shared by the menu relay, the Python relay
    /// and the Gate. An act needs, in this order: a menu `final`, then exactly
    /// one confirm card from Python to the menu, then the menu's confirm frame
    /// with that same token within the window, actually forwarded to Python,
    /// then a complete observation STARTED after that, then one act matching
    /// the card. Anything off-sequence withholds permission irrevocably; the
    /// frame still reaches Python, which reports its own error. The lock is
    /// never held across I/O. Every deadline counts from the card's issuance:
    /// approving late never buys more time, and nothing extends a card.
    final class Consent: @unchecked Sendable {
        static let windowSeconds: Double = 30
        struct Card {
            let token: String
            let kind: String
            let amount: Int64
            /// What the person read: required, whole, checked against the element.
            let label: String
            /// The field's number when shown; nil only for an empty field.
            let previous: Int64?
            let frame: [Double]
            let issued: Double
            /// The last complete observation before the card (pre-release).
            let snapshot: [[String: Any]]
            /// A scroll card only: what the person read, and the ready area it
            /// was shown for. nil on every amount, flow or submit card.
            var scroll: ScrollCard? = nil
        }
        struct ScrollCard {
            let direction: String
            let from: Int64
            let to: Int64
            let area: ScrollArea
        }
        static let scrollCardKeys: Set<String> = ["epoch", "state", "reason", "kind", "token", "direction",
                                                  "scroll_from", "scroll_to", "window_frame", "target_frame"]
        private let lock = NSLock()
        private let clock: @Sendable () -> Double
        private var finalSeen = false
        private var withheld = false
        private var consumed = false
        private var card: Card?
        private var approvedAt: Double?
        /// A valid confirm being written to Python right now.
        private var approving: String?
        private var lastComplete: [[String: Any]] = []
        /// The latest dedicated scroll observation's area, when it was ready.
        private var lastScroll: ScrollArea?
        /// The helper's own readback of the one scroll act said verified.
        private var scrollVerified = false

        init(clock: @escaping @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime }) { self.clock = clock }

        var isWithheld: Bool { lock.lock(); defer { lock.unlock() }; return withheld }
        /// A menu `final` was already relayed for this directive.
        var hasFinal: Bool { lock.lock(); defer { lock.unlock() }; return finalSeen }

        /// Menu → Python speech (`partial` or `final`). The final ends the
        /// directive's speech: any speech after it — a repeated final, a new
        /// partial, anything after the card — is a new directive, which this
        /// run can never approve. The frame still reaches Python.
        func noteSpeech(_ type: String) {
            lock.lock(); defer { lock.unlock() }
            if finalSeen || card != nil { withheld = true }
            if type == "final" { finalSeen = true }
        }

        func noteFinal() { noteSpeech("final") }

        /// A validated Python → menu confirm frame, recorded before it is written.
        func noteCard(_ frame: [String: Any]) {
            lock.lock(); defer { lock.unlock() }
            if frame["kind"] as? String == "scroll" { noteScrollCardLocked(frame); return }
            let previous = frame["previous"].map { HaejoLive.integer($0, 0...999_999_999_999) }
            guard finalSeen, card == nil, !withheld,
                  let token = frame["token"] as? String, let kind = frame["kind"] as? String,
                  ["set_amount", "flow", "submit"].contains(kind),
                  let amount = HaejoLive.integer(frame["amount"], 1...999_999_999_999),
                  let label = frame["label"] as? String, HaejoLive.isDisplayLabel(label),
                  previous != .some(nil), !(kind == "submit" && previous != nil),
                  let target = HaejoLive.numbers(frame["target_frame"]), target.count == 4,
                  !lastComplete.isEmpty else { withheld = true; return }
            card = Card(token: token, kind: kind, amount: amount, label: label, previous: previous ?? nil,
                        frame: target, issued: clock(), snapshot: lastComplete)
        }

        /// A scroll card: exactly its own keys, the direction's one target from
        /// scroll_from, and the latest ready area at that position and frame.
        /// Caller holds `lock`.
        private func noteScrollCardLocked(_ frame: [String: Any]) {
            guard finalSeen, card == nil, !withheld, Set(frame.keys) == Consent.scrollCardKeys,
                  frame["state"] as? String == "confirm",
                  frame["reason"] as? String == "awaiting_scroll_confirmation",
                  let token = frame["token"] as? String, HaejoLive.isLowerHex(token, count: 32),
                  let direction = frame["direction"] as? String,
                  let from = HaejoLive.integer(frame["scroll_from"], 0...1000),
                  let to = HaejoLive.integer(frame["scroll_to"], 0...1000),
                  HaejoLive.scrollTarget(direction, from: from) == to,
                  HaejoLive.isFrame(frame["target_frame"]), let target = HaejoLive.numbers(frame["target_frame"]),
                  HaejoLive.isFrame(frame["window_frame"]),
                  let area = lastScroll, area.position == from,
                  HaejoLive.sameFrame(frame["target_frame"], area.frame) else { withheld = true; return }
            card = Card(token: token, kind: "scroll", amount: 0, label: "", previous: nil, frame: target,
                        issued: clock(), snapshot: [],
                        scroll: ScrollCard(direction: direction, from: from, to: to, area: area))
        }

        /// The latest dedicated scroll observation: its ready area, or nil.
        func noteScroll(_ area: ScrollArea?) {
            lock.lock(); lastScroll = area; lock.unlock()
        }

        /// The helper's reply to the one scroll act: verified or not.
        func noteScrollOutcome(verified: Bool) {
            lock.lock(); scrollVerified = verified; lock.unlock()
        }

        /// The one scroll act, against the scroll card and the area of a fresh
        /// dedicated observation started after the approval. Consumes the
        /// approval on success. Never grants set_value or click.
        func permitsScroll(_ action: [String: Any], binding: String, fresh: ScrollArea) -> Bool {
            lock.lock(); defer { lock.unlock() }
            guard !withheld, !consumed, let card, approvedAt != nil, cardCurrent(card),
                  card.kind == "scroll", let shown = card.scroll,
                  let act = HaejoLive.scrollAction(action) else { return false }
            // Same area, same binding, same bar position, same frame: as the
            // card showed it and as observed after the approval.
            guard act.index == fresh.index, act.index == shown.area.index,
                  binding == fresh.binding, binding == shown.area.binding,
                  fresh.position == shown.from, shown.area.position == shown.from,
                  HaejoLive.sameFrame(fresh.frame, card.frame), HaejoLive.sameFrame(shown.area.frame, card.frame),
                  act.to == shown.to, HaejoLive.scrollTarget(shown.direction, from: fresh.position) == act.to
            else { return false }
            consumed = true
            return true
        }

        /// Python → menu, beyond the frame's own shape: a scroll `verified`
        /// only after the helper itself verified the one scroll act, and only
        /// with the card's direction and positions; once a scroll act was
        /// approved, no other kind may claim `verified`.
        func replyAllowed(_ frame: [String: Any]) -> Bool {
            lock.lock(); defer { lock.unlock() }
            guard frame["state"] as? String == "verified" else { return true }
            let scrollCard = consumed ? card?.scroll : nil
            guard frame["kind"] as? String == "scroll" else { return scrollCard == nil }
            guard let shown = scrollCard, scrollVerified else { return false }
            return frame["direction"] as? String == shown.direction
                && HaejoLive.integer(frame["scroll_from"], 0...1000) == shown.from
                && HaejoLive.integer(frame["scroll_to"], 0...1000) == shown.to
        }

        /// Still inside the card's own 30 s, counted from issuance.
        private func cardCurrent(_ card: Card) -> Bool { clock() - card.issued <= Consent.windowSeconds }

        /// Menu → Python confirm, before it is forwarded. false withholds for good.
        func checkConfirm(_ token: String) -> Bool {
            lock.lock(); defer { lock.unlock() }
            let valid = !withheld && approvedAt == nil && approving == nil && card.map {
                $0.token == token && cardCurrent($0)
            } == true
            if valid { approving = token } else { withheld = true }
            return valid
        }

        /// The confirm frame with this token reached Python.
        func approve(_ token: String) {
            lock.lock(); defer { lock.unlock() }
            if !withheld, approvedAt == nil, approving == token { approvedAt = clock() }
            approving = nil
        }

        func withhold() { lock.lock(); withheld = true; approving = nil; lock.unlock() }

        /// Is an observe starting now one that happens after the approval?
        /// While a valid confirm is being written to Python, wait (briefly,
        /// lock released) for the write to finish rather than misjudge it.
        var approvedNow: Bool {
            let until = ProcessInfo.processInfo.systemUptime + 0.5
            while true {
                lock.lock()
                if approving != nil && ProcessInfo.processInfo.systemUptime < until {
                    lock.unlock(); usleep(2_000); continue
                }
                defer { lock.unlock() }
                guard !withheld, !consumed, approving == nil, approvedAt != nil, let card else { return false }
                return cardCurrent(card)
            }
        }

        func noteComplete(_ items: [[String: Any]]) {
            lock.lock(); lastComplete = items; lock.unlock()
        }

        /// The one act, against the card and a fresh post-approval observation.
        /// Consumes the approval on success.
        func permits(_ action: [String: Any], binding: String, fresh: [[String: Any]]) -> Bool {
            lock.lock(); defer { lock.unlock() }
            guard !withheld, !consumed, let card, approvedAt != nil, cardCurrent(card),
                  card.scroll == nil, card.kind != "scroll",
                  let name = action["name"] as? String,
                  let index = HaejoLive.integer(action["element_index"], 0...99_999),
                  !binding.isEmpty else { return false }
            let submit = card.kind == "submit"
            if submit {
                guard name == "click" else { return false }
            } else {
                guard name == "set_value", action["value"] as? String == String(card.amount) else { return false }
            }
            // The fresh target: at the named index, this binding, the card's
            // frame, enabled, and the role the action needs.
            let atIndex = fresh.filter { HaejoLive.integer($0["index"], 0...99_999) == index }
            guard atIndex.count == 1, let item = atIndex.first, item["binding"] as? String == binding,
                  HaejoLive.sameFrame(item["frame"], card.frame), (item["enabled"] as? Bool) == true,
                  item["role"] as? String == (submit ? "AXButton" : "AXTextField") else { return false }
            // The same element the card was shown for: unchanged since then.
            guard let shown = HaejoLive.unique(card.snapshot, "binding", binding),
                  HaejoLive.sameFrame(shown["frame"], card.frame) else { return false }
            if submit {
                // The paired amount field holds exactly the card's amount and
                // label, now and when the card was shown.
                guard let identifier = item["identifier"] as? String, let key = HaejoLive.submitKey(identifier),
                      shown["identifier"] as? String == identifier else { return false }
                let pairedID = "haejo-live-\(key)-amount"
                guard let paired = HaejoLive.unique(fresh, "identifier", pairedID),
                      let before = HaejoLive.unique(card.snapshot, "identifier", pairedID),
                      paired["value"] as? String == String(card.amount),
                      before["value"] as? String == String(card.amount),
                      paired["label"] as? String == card.label,
                      before["label"] as? String == card.label else { return false }
            } else {
                // The field the person read about: its label as the card
                // showed it, and the old amount the card claimed — unchanged.
                guard let label = shown["label"] as? String, item["label"] as? String == label,
                      Consent.labelMatches(card, target: label),
                      let value = shown["value"] as? String, item["value"] as? String == value,
                      Consent.previousMatches(card.previous, value: value) else { return false }
            }
            consumed = true
            return true
        }

        /// set_amount shows the field's own label; a saved flow shows
        /// "<flow name> · <field label>".
        static func labelMatches(_ card: Card, target: String) -> Bool {
            guard card.kind == "flow" else { return card.label == target }
            let suffix = " · " + target
            return card.label.hasSuffix(suffix) && card.label.count > suffix.count
        }

        /// "" ↔ no previous; digits ↔ exactly that previous.
        static func previousMatches(_ previous: Int64?, value: String) -> Bool {
            if value.isEmpty { return previous == nil }
            guard HaejoLive.decimalOrZero(value), let number = Int64(value) else { return false }
            return previous == number
        }
    }

    /// Per-connection request gate. Used from the relay thread only. Any
    /// refusal closes it: the run is over for helper traffic.
    ///
    /// The act needs a current observation: `observed` is the obs_id of the
    /// latest COMPLETE observation the helper returned with this epoch's live
    /// block. Any observe or release_targets request clears it first, so a
    /// release invalidates until a NEW observation, an incomplete or failed
    /// observation never authorizes, and an older id is stale. The one-act
    /// count survives everything, release included.
    final class Gate {
        let directive: Directive
        /// Default: a consent nobody gave, so no act is ever forwarded.
        let consent: Consent
        private(set) var actsForwarded = 0
        private(set) var closed = false
        private(set) var observed: String?
        /// The in-flight observe was STARTED after the approval was forwarded.
        private var pendingAfterApproval = false
        private var observedAfterApproval = false
        private var observedItems: [[String: Any]] = []
        /// Every pong so far advertised live.scroll_v1 (one that did not
        /// retires it for the run).
        private(set) var helperScroll = false
        private var pongs = 0
        /// The in-flight observe carries the private scroll flag.
        private var pendingScroll = false
        /// The latest dedicated observation's obs_id and READY area: the only
        /// thing a scroll_vertical may act on, and nothing else may.
        private var observedScroll: (obs: String, area: ScrollArea)?
        /// The obs_id of the forwarded scroll act, until its reply.
        private var scrollActObs: String?
        init(_ directive: Directive, consent: Consent = Consent()) {
            self.directive = directive
            self.consent = consent
        }

        func close() { closed = true }

        /// What the pong Python sees carries: the scroll one only while the
        /// helper advertises its own.
        var launcherCapabilities: [String] {
            helperScroll ? [HaejoLive.launcherCapability, HaejoLive.launcherScrollCapability]
                         : [HaejoLive.launcherCapability]
        }

        func admit(_ request: [String: Any]) -> Decision {
            let decision = decide(request)
            if case .refuse = decision { closed = true }
            return decision
        }

        private func pinned(_ msg: [String: Any]) -> Bool {
            msg["target"] as? String == directive.bundle
                && HaejoLive.integer(msg["window_scope_id"], 1...Int64(UInt32.max)) == Int64(directive.windowID)
        }

        private func forgetObservation() {
            observed = nil
            observedItems = []
            observedAfterApproval = false
            pendingAfterApproval = false
            observedScroll = nil
            pendingScroll = false
        }

        private func injected(_ msg: [String: Any]) -> [String: Any] {
            var out = msg
            out["live_epoch"] = directive.epoch
            out["live_pid"] = Int(directive.pid)
            return out
        }

        private func decide(_ request: [String: Any]) -> Decision {
            guard !closed else { return .refuse("live_invalidated") }
            var msg = request
            let binding = msg.removeValue(forKey: "live_binding")
            let scrollFlag = msg.removeValue(forKey: "live_scroll")
            // A scroll act is checked by its own exact rules first; the
            // ordinary validator then sees a private copy whose action is the
            // approved vertical intent in the ordinary `scroll` shape. What is
            // forwarded is the original scroll_vertical, never that copy.
            let scrollAct = msg["type"] as? String == "act"
                && (msg["action"] as? [String: Any])?["name"] as? String == "scroll_vertical"
            var vettable = msg
            if scrollAct {
                guard binding != nil else { return .refuse("live_binding_required") }
                guard scrollFlag == nil, Set(msg.keys) == HaejoLive.scrollActKeys,
                      let act = HaejoLive.scrollAction(msg["action"]) else { return .refuse("live_action_refused") }
                guard helperScroll else { return .refuse("scroll_not_supported") }
                guard actsForwarded == 0 else { return .refuse("live_act_limit") }
                guard let current = observedScroll, current.obs == msg["obs_id"] as? String else {
                    return .refuse("live_observation_required")
                }
                guard HaejoLive.scrollLegal(from: current.area.position, to: act.to) else {
                    return .refuse("live_action_refused")
                }
                vettable["action"] = ["name": "scroll", "element_index": Int(act.index),
                                      "direction": act.to > current.area.position ? "down" : "up"]
            }
            // The ordinary validator, unchanged, sees the request without the
            // live fields Python may send; live_epoch/live_pid are unknown
            // top-level fields there and refused.
            guard vetted(vettable) == nil, let type = msg["type"] as? String else { return .refuse("rejected_by_launcher") }
            let keys = Set(msg.keys)
            // The scroll flag: exactly `true`, on an observe, and only once the
            // helper advertised live.scroll_v1.
            if scrollFlag != nil {
                guard type == "observe", HaejoLive.isBoolean(scrollFlag), (scrollFlag as? Bool) == true else {
                    return .refuse("live_request_refused")
                }
                guard helperScroll else { return .refuse("scroll_not_supported") }
            }
            switch type {
            case "ping", "release_targets":
                guard binding == nil, keys == ["type"] else { return .refuse("live_request_refused") }
                if type == "release_targets" { forgetObservation() }
                return .forward(msg)
            case "act" where scrollAct:
                guard let bound = binding as? String, HaejoLive.isLowerHex(bound, count: 64) else {
                    return .refuse("live_binding_required")
                }
                guard pinned(msg) else { return .refuse("live_action_refused") }
                guard actsForwarded == 0 else { return .refuse("live_act_limit") }
                guard let current = observedScroll, observedAfterApproval,
                      let action = msg["action"] as? [String: Any],
                      consent.permitsScroll(action, binding: bound, fresh: current.area) else {
                    consent.withhold()
                    return .refuse("live_confirmation_required")
                }
                actsForwarded += 1
                scrollActObs = current.obs
                forgetObservation()
                var out = injected(msg)
                out["live_binding"] = bound
                return .forward(out)
            case "observe":
                guard binding == nil, keys.isSubset(of: ["type", "target", "window_scope_id", "require_window", "window_identity"]),
                      pinned(msg),
                      msg["require_window"] == nil || HaejoLive.isBoolean(msg["require_window"]),
                      msg["window_identity"] == nil || HaejoLive.isBoolean(msg["window_identity"]) else {
                    return .refuse("live_request_refused")
                }
                forgetObservation()
                pendingAfterApproval = consent.approvedNow
                var out = injected(msg)
                if scrollFlag != nil {
                    pendingScroll = true
                    out["live_scroll"] = true
                }
                return .forward(out)
            case "act":
                guard let bound = binding as? String, HaejoLive.isLowerHex(bound, count: 64) else {
                    return .refuse("live_binding_required")
                }
                guard keys.isSubset(of: ["type", "obs_id", "target", "window_scope_id", "action", "click_deadline_uptime", "expect"]),
                      keys.isSuperset(of: ["type", "obs_id", "target", "window_scope_id", "action"]),
                      let obs = msg["obs_id"] as? String, (1...128).contains(obs.utf8.count),
                      pinned(msg), let action = msg["action"] as? [String: Any],
                      HaejoLive.actionAllowed(action) else { return .refuse("live_action_refused") }
                guard actsForwarded == 0 else { return .refuse("live_act_limit") }
                guard let current = observed, current == obs else { return .refuse("live_observation_required") }
                guard observedAfterApproval,
                      consent.permits(action, binding: bound, fresh: observedItems) else {
                    consent.withhold()
                    return .refuse("live_confirmation_required")
                }
                actsForwarded += 1
                forgetObservation()
                var out = injected(msg)
                out["live_binding"] = bound
                return .forward(out)
            default:
                return .refuse("live_type_refused")
            }
        }

        /// Does the helper's reply keep the live contract? false closes the
        /// run. A complete, matching observation becomes the current one.
        func accept(to type: String, _ reply: [String: Any]) -> Bool {
            switch (type, reply["type"] as? String) {
            case ("ping", "pong"?):
                guard let caps = reply["capabilities"] as? [String] else { return false }
                helperScroll = (pongs == 0 || helperScroll) && caps.contains(HaejoLive.helperScrollCapability)
                pongs += 1
                return HaejoLive.requiredHelperCapabilities.isSubset(of: Set(caps))
            case ("observe", "observation"?):
                let scroll = pendingScroll
                pendingScroll = false
                guard let live = reply["live"] as? [String: Any],
                      live["epoch"] as? String == directive.epoch,
                      HaejoLive.integer(live["pid"], 1...Int64(Int32.max)) == Int64(directive.pid),
                      HaejoLive.integer(live["window_id"], 1...Int64(UInt32.max)) == Int64(directive.windowID),
                      HaejoLive.isBoolean(live["complete"]), live["items"] is [Any] else { return false }
                if scroll {
                    // The dedicated shape, exactly: never a claim of a full
                    // item observation, so never usable for set_value/click.
                    guard Set(live.keys) == HaejoLive.scrollLiveKeys, HaejoLive.isFrame(live["window_frame"]),
                          (live["complete"] as? Bool) == false, (live["items"] as? [Any])?.isEmpty == true,
                          let reading = HaejoLive.scrollReading(live["scroll"]) else { return false }
                    if case .ready(let area) = reading {
                        guard let obs = reply["obs_id"] as? String, (1...128).contains(obs.utf8.count) else { return false }
                        observedScroll = (obs, area)
                        observedAfterApproval = pendingAfterApproval
                        consent.noteScroll(area)
                    } else {
                        consent.noteScroll(nil)
                    }
                    pendingAfterApproval = false
                    return true
                }
                // An ordinary live observation never carries a scroll block.
                guard live["scroll"] == nil else { return false }
                if (live["complete"] as? Bool) == true, let obs = reply["obs_id"] as? String,
                   (1...128).contains(obs.utf8.count), let items = live["items"] as? [[String: Any]] {
                    observed = obs
                    observedItems = items
                    observedAfterApproval = pendingAfterApproval
                    consent.noteComplete(items)
                }
                pendingAfterApproval = false
                return true
            case ("release_targets", "targets_released"?):
                // The bound snapshot is gone; the helper must say so.
                return HaejoLive.isBoolean(reply["observation_invalidated"])
                    && (reply["observation_invalidated"] as? Bool) == true
            case ("observe", _):
                pendingScroll = false
                return true
            case ("act", let replyType):
                guard let obs = scrollActObs else { return true }
                scrollActObs = nil
                return acceptScrollAct(obs, replyType, reply)
            default:
                return true
            }
        }

        /// The helper's answer to the one scroll act: acted with the readback
        /// it did itself, or an error. Records whether it verified.
        private func acceptScrollAct(_ obs: String, _ replyType: String?, _ reply: [String: Any]) -> Bool {
            consent.noteScrollOutcome(verified: false)
            let live = reply["live"] as? [String: Any]
            func ours(_ outcomes: Set<String>) -> Bool {
                guard let live, Set(live.keys) == ["epoch", "outcome", "kind"],
                      live["epoch"] as? String == directive.epoch, live["kind"] as? String == "scroll",
                      let outcome = live["outcome"] as? String else { return false }
                return outcomes.contains(outcome)
            }
            switch replyType {
            case "acted"?:
                guard Set(reply.keys) == ["type", "action", "obs_id", "unverified", "live"],
                      reply["action"] as? String == "scroll_vertical", reply["obs_id"] as? String == obs,
                      HaejoLive.isBoolean(reply["unverified"]), let unverified = reply["unverified"] as? Bool,
                      ours(unverified ? ["dispatched"] : ["verified"]) else { return false }
                consent.noteScrollOutcome(verified: !unverified)
                return true
            case "error"?:
                // Not verified, whatever else it says; a live block, when
                // present, must be this epoch's scroll and never claim success.
                return reply["live"] == nil || ours(["not_started", "unknown", "dispatched"])
            default:
                return false
            }
        }
    }

    // MARK: Menu frames

    static let replyKeys: Set<String> = ["epoch", "state", "reason", "label", "amount", "previous", "row", "kind",
                                         "token", "window_frame", "target_frame", "number", "reference",
                                         "direction", "scroll_from", "scroll_to",
                                         "counts", "ordered", "mark_kind", "marks"]
    static let replyStates: Set<String> = ["preview", "located", "confirm", "held", "stopped", "verified",
                                           "dispatched", "unknown", "error", "surveyed"]
    static let replyKinds: Set<String> = ["set_amount", "submit", "flow", "locate", "scroll", "survey"]
    static let scrollFields: Set<String> = ["direction", "scroll_from", "scroll_to"]

    // MARK: Read-only survey (kind:survey)
    //
    // A count of visible role members and, on request, numbered marks for one
    // role. No token, no card, no consent and no helper traffic of its own: a
    // closed display frame, never a step toward an effect.

    /// The fixed role order; `ordered` follows it.
    static let surveyRoles = ["button", "link", "search", "text", "checkbox", "radio", "popup"]
    static let surveyFields: Set<String> = ["counts", "ordered", "mark_kind", "marks"]
    static let surveyReasons: Set<String> = ["survey_counted", "survey_marked"]
    static let surveyCountedKeys: Set<String> = ["epoch", "state", "kind", "reason", "counts", "ordered", "window_frame"]
    static let surveyMarkedKeys: Set<String> = surveyCountedKeys.union(["mark_kind", "marks"])
    static let surveyMaxMarks = 12

    /// [x, y, w, h] as genuine integers: |x|, |y| ≤ 1e6, minSide ≤ w, h ≤ 1e5.
    static func intRect(_ raw: Any?, minSide: Int64) -> [Int64]? {
        guard let values = raw as? [Any], values.count == 4 else { return nil }
        let out = values.enumerated().compactMap { index, value in
            integer(value, index < 2 ? -1_000_000...1_000_000 : minSide...100_000)
        }
        return out.count == 4 ? out : nil
    }

    /// The whole kind:survey frame: `surveyed` with its exact keys, or a bare
    /// {epoch,state,kind,reason} held/stopped/error. Nothing else.
    static func surveyReplyAllowed(_ frame: [String: Any], state: String, reason: String) -> Bool {
        let keys = Set(frame.keys)
        switch state {
        case "held", "stopped", "error":
            return keys == ["epoch", "state", "kind", "reason"] && !surveyReasons.contains(reason)
        case "surveyed":
            break
        default:
            return false
        }
        let marked = reason == "survey_marked"
        guard surveyReasons.contains(reason), keys == (marked ? surveyMarkedKeys : surveyCountedKeys),
              let window = intRect(frame["window_frame"], minSide: 1),
              let rawCounts = frame["counts"] as? [String: Any], Set(rawCounts.keys) == Set(surveyRoles),
              let rawOrdered = frame["ordered"] as? [Any], rawOrdered.count <= surveyRoles.count else { return false }
        var counts: [String: Int64] = [:]
        for role in surveyRoles {
            guard let count = integer(rawCounts[role], 0...200) else { return false }
            counts[role] = count
        }
        // A subset of the positive roles, without repeats, in the fixed order.
        var last = -1
        var ordered: Set<String> = []
        for raw in rawOrdered {
            guard let role = raw as? String, let rank = surveyRoles.firstIndex(of: role), rank > last,
                  (counts[role] ?? 0) > 0 else { return false }
            last = rank
            ordered.insert(role)
        }
        guard marked else { return true }
        guard let kind = frame["mark_kind"] as? String, ordered.contains(kind),
              let rows = frame["marks"] as? [Any], (1...surveyMaxMarks).contains(rows.count) else { return false }
        let highest = min(Int64(surveyMaxMarks), counts[kind] ?? 0)
        guard highest >= 1 else { return false }
        var previous: Int64 = 0
        var rects: [[Int64]] = []
        for raw in rows {
            guard let row = raw as? [Any], row.count == 5,
                  let number = integer(row[0], 1...highest), number > previous,
                  let rect = intRect(Array(row[1...]), minSide: 4),
                  rect[0] >= window[0], rect[1] >= window[1],
                  rect[0] + rect[2] <= window[0] + window[2], rect[1] + rect[3] <= window[1] + window[3] else {
                return false
            }
            // No two marks may overlap (touching edges are fine).
            if rects.contains(where: { other in
                rect[0] < other[0] + other[2] && other[0] < rect[0] + rect[2]
                    && rect[1] < other[1] + other[3] && other[1] < rect[1] + rect[3]
            }) { return false }
            previous = number
            rects.append(rect)
        }
        return true
    }

    /// A kind:scroll frame, exactly: the card, the verified readback, or a
    /// bare {epoch,state,kind,reason}. Never a label, amount, row, number,
    /// reference; never located or dispatched.
    static func scrollReplyAllowed(_ frame: [String: Any], state: String, reason: String) -> Bool {
        let keys = Set(frame.keys)
        func positions() -> Bool {
            guard let direction = frame["direction"] as? String,
                  let from = integer(frame["scroll_from"], 0...1000),
                  let to = integer(frame["scroll_to"], 0...1000) else { return false }
            return scrollTarget(direction, from: from) == to
        }
        switch state {
        case "confirm":
            return keys == Consent.scrollCardKeys && reason == "awaiting_scroll_confirmation" && positions()
        case "verified":
            return keys == ["epoch", "state", "kind", "reason", "direction", "scroll_from", "scroll_to"]
                && reason == "scroll_matched" && positions()
        case "unknown":
            return keys == ["epoch", "state", "kind", "reason"] && reason == "dispatch_unknown"
        case "located", "dispatched":
            return false
        default:
            return keys == ["epoch", "state", "kind", "reason"]
                && reason != "awaiting_scroll_confirmation" && reason != "scroll_matched"
        }
    }

    static func jsonObject(_ line: Data, limit: Int) -> [String: Any]? {
        // JSONSerialization drops a U+FEFF at the start of a string, raw or
        // escaped, so the label check would never see it: no frame may carry
        // one in either spelling.
        let folded = Data(line.map { (0x41...0x5A).contains($0) ? $0 | 0x20 : $0 })
        guard line.count <= limit, String(data: line, encoding: .utf8) != nil,
              line.range(of: Data([0xEF, 0xBB, 0xBF])) == nil,
              folded.range(of: Data("\\ufeff".utf8)) == nil else { return nil }
        return (try? JSONSerialization.jsonObject(with: line)) as? [String: Any]
    }

    /// An optional `reference`: a passive, display-only digest of the previous
    /// directive's located item. Present means exactly 64 lowercase hex.
    static func referenceAllowed(_ frame: [String: Any]) -> Bool {
        guard let raw = frame["reference"] else { return true }
        guard let text = raw as? String else { return false }
        return isLowerHex(text, count: 64)
    }

    /// Menu → Python: {epoch,type:partial|final,text[,reference]} or
    /// {epoch,type:confirm,token}. A confirm never carries a reference.
    static func menuRequest(_ line: Data, epoch: String) -> [String: Any]? {
        guard let frame = jsonObject(line, limit: maxMenuFrameBytes), frame["epoch"] as? String == epoch,
              let type = frame["type"] as? String else { return nil }
        switch type {
        case "partial", "final":
            let keys = Set(frame.keys)
            guard keys == ["epoch", "type", "text"] || keys == ["epoch", "type", "text", "reference"],
                  referenceAllowed(frame), let text = frame["text"] as? String,
                  text.utf8.count <= maxTextBytes else { return nil }
        case "confirm":
            guard Set(frame.keys) == ["epoch", "type", "token"], let token = frame["token"] as? String,
                  isLowerHex(token, count: 32) else { return nil }
        default:
            return nil
        }
        return frame
    }

    /// Whole spoken stops the launcher may act on without Python: the same
    /// 22 words as haejo.live_intent._STOP and the panel's LiveText, written
    /// without spaces and compared as exact UTF-8 bytes (a decomposed or
    /// look-alike spelling is not one and simply reaches Python).
    static let stopWords: Set<[UInt8]> = Set(["멈춰", "멈춰줘", "멈춰요", "멈춰주세요", "그만", "그만해", "그만해줘",
                                              "그만해요", "그만해주세요", "중지", "중지해", "중지해줘", "정지", "정지해",
                                              "정지해줘", "중단", "중단해", "중단해줘", "중단해주세요", "스톱", "stop",
                                              "잠깐멈춰"].map { Array($0.utf8) })

    /// The final's whole text is one stop word: surrounding ASCII spaces and
    /// one trailing "." or "!" aside, nothing else — no substring, no
    /// negation, no sentence. ASCII letters fold to lower case. A Korean word
    /// may be split by single ASCII spaces between precomposed syllables
    /// ("멈춰 주세요"); nothing else may sit between them, and "stop" is never split.
    static func isStopText(_ text: String) -> Bool {
        var bytes = Array(text.utf8)
        guard bytes.count <= 64 else { return false }
        while bytes.first == 0x20 { bytes.removeFirst() }
        while bytes.last == 0x20 { bytes.removeLast() }
        if let last = bytes.last, last == 0x2E || last == 0x21 { bytes.removeLast() }
        while bytes.last == 0x20 { bytes.removeLast() }
        if bytes.contains(0x20) {
            guard let inner = String(bytes: bytes, encoding: .utf8),
                  !inner.contains("  "),
                  inner.unicodeScalars.allSatisfy({ $0 == " " || (0xAC00...0xD7A3).contains($0.value) }) else { return false }
            bytes.removeAll { $0 == 0x20 }
        }
        return stopWords.contains(bytes.map { (0x41...0x5A).contains($0) ? $0 | 0x20 : $0 })
    }

    static func isFrame(_ raw: Any?) -> Bool {
        guard let values = raw as? [Any], values.count == 4 else { return false }
        // [x, y, w, h]: |x|, |y| ≤ 1e6 and 0 < w, h ≤ 100_000, all finite.
        for (index, value) in values.enumerated() {
            guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return false }
            let v = number.doubleValue
            guard v.isFinite, index < 2 ? abs(v) <= 1_000_000 : (v > 0 && v <= 100_000) else { return false }
        }
        return true
    }

    /// Python → menu: static states and codes, bounded numbers and frames, a
    /// label for local display, and a token only on a confirm card.
    static func pythonReply(_ line: Data, epoch: String) -> [String: Any]? {
        guard let frame = jsonObject(line, limit: maxReplyFrameBytes), Set(frame.keys).isSubset(of: replyKeys),
              frame["epoch"] as? String == epoch,
              let state = frame["state"] as? String, replyStates.contains(state),
              let reason = frame["reason"] as? String, isReason(reason),
              (frame["token"] != nil) == (state == "confirm") else { return nil }
        if let raw = frame["token"] {
            guard let token = raw as? String, isLowerHex(token, count: 32) else { return nil }
        }
        // A located item's one-use digest, and nothing else: never on a
        // card, a write, a submit or a flow.
        if frame["reference"] != nil {
            guard state == "located", frame["kind"] as? String == "locate", referenceAllowed(frame) else { return nil }
        }
        if let raw = frame["label"] {
            guard let label = raw as? String, isDisplayLabel(label) else { return nil }
        }
        for key in ["amount", "previous"] where frame[key] != nil {
            guard integer(frame[key], 0...999_999_999_999) != nil else { return nil }
        }
        if frame["number"] != nil, integer(frame["number"], 0...9_999) == nil { return nil }
        if frame["row"] != nil, integer(frame["row"], 1...100_000) == nil { return nil }
        if let raw = frame["kind"] {
            guard let kind = raw as? String, replyKinds.contains(kind) else { return nil }
        }
        // Scroll fields live on kind:scroll frames only, and those carry
        // nothing of the amount path.
        if frame["kind"] as? String == "scroll" {
            guard scrollReplyAllowed(frame, state: state, reason: reason) else { return nil }
        } else if !scrollFields.isDisjoint(with: frame.keys)
                    || reason == "awaiting_scroll_confirmation" || reason == "scroll_matched" {
            return nil
        }
        // Survey fields and the surveyed state live on kind:survey frames
        // only, and those carry nothing else.
        if frame["kind"] as? String == "survey" {
            guard surveyReplyAllowed(frame, state: state, reason: reason) else { return nil }
        } else if state == "surveyed" || !surveyFields.isDisjoint(with: frame.keys) || surveyReasons.contains(reason) {
            return nil
        }
        for key in ["window_frame", "target_frame"] where frame[key] != nil {
            guard isFrame(frame[key]) else { return nil }
        }
        return frame
    }

    enum Line { case line(Data), end, oversize }

    static func readLine(_ fd: Int32, _ buffer: inout Data, limit: Int) -> Line {
        while true {
            if let newline = buffer.firstIndex(of: 0x0A) {
                let line = Data(buffer[buffer.startIndex..<newline])
                buffer = Data(buffer[buffer.index(after: newline)...])
                return line.count > limit ? .oversize : .line(line)
            }
            if buffer.count > limit { return .oversize }
            var chunk = [UInt8](repeating: 0, count: 16384)
            let count = read(fd, &chunk, chunk.count)
            if count < 0 && errno == EINTR { continue }
            if count <= 0 { return .end }
            buffer.append(contentsOf: chunk[0..<count])
        }
    }

    // MARK: Run

    /// The state the relay threads, the signal handler and the deadline share.
    final class Run: @unchecked Sendable {
        let epoch: String
        private let lock = NSLock()
        private let menuLock = NSLock()
        private var aborted = false
        /// No more helper traffic, ever (menu EOF, abort). Terminal.
        private var revoked = false
        private var reaped = false
        private var exitStatus: Int32 = 0
        private var helperFD: Int32 = -1
        private var childIn: Int32 = -1
        private var childPID: pid_t = 0
        private var actName: String?
        /// Python is waiting on a helper request (connect, ping, observe, ...).
        private var helperCalling = false
        /// Guarded by menuLock.
        private var menuWritable = true
        /// Python's own outcome (anything but preview or confirm) began going
        /// to the menu, delivered or still being written. Guarded by `lock`.
        private var outcomeClaimed = false
        /// A spoken stop's terminal frame not yet written: whoever holds
        /// menuLock next writes it, after the frame it is writing. Guarded by `lock`.
        private var pendingTerminal: Data?
        private let menuOut: Int32

        init(epoch: String, menuOut: Int32) { self.epoch = epoch; self.menuOut = menuOut }

        var isAborted: Bool { lock.lock(); defer { lock.unlock() }; return aborted }
        var helperAllowed: Bool { lock.lock(); defer { lock.unlock() }; return !aborted && !revoked }
        var clickSent: Bool { lock.lock(); defer { lock.unlock() }; return actName == "click" }
        var helperBusy: Bool { lock.lock(); defer { lock.unlock() }; return helperCalling }

        /// The helper relay marks the span from connect to reply.
        func helperCall(_ busy: Bool) { lock.lock(); helperCalling = busy; lock.unlock() }

        func started(child: pid_t, input: Int32) {
            lock.lock(); childPID = child; childIn = input; let late = aborted; lock.unlock()
            if late { stopChild() }
        }

        /// The authenticated helper connection, unless helper traffic was
        /// already revoked (a connect that raced the menu's EOF or a stop).
        func adopt(helper fd: Int32) -> Bool {
            lock.lock(); defer { lock.unlock() }
            guard !aborted, !revoked else { return false }
            helperFD = fd
            return true
        }

        /// Called before an act is written: from now on a stop is `unknown`.
        func noteAct(_ name: String) { lock.lock(); actName = name; lock.unlock() }

        /// The relay thread's own end of the helper connection.
        func dropHelper() {
            lock.lock(); defer { lock.unlock() }
            if helperFD >= 0 { shutdown(helperFD, SHUT_RDWR); close(helperFD) }
            helperFD = -1
        }

        /// Signal the child only while it is ours and unreaped: waitpid and
        /// every kill happen under this lock, so the pid cannot have been
        /// reaped (and reused) in between. Caller holds `lock`.
        private func signalChildLocked(_ number: Int32) {
            if childPID > 0 && !reaped { kill(childPID, number) }
        }

        /// One nonblocking wait. Returns the wait status once Python exited.
        func reapIfExited() -> Int32? {
            lock.lock(); defer { lock.unlock() }
            if reaped { return exitStatus }
            guard childPID > 0 else { return nil }
            while true {
                var status: Int32 = 0
                let done = waitpid(childPID, &status, WNOHANG)
                if done == childPID { reaped = true; exitStatus = status; return status }
                if done == 0 { return nil }
                if errno == EINTR { continue }
                // ECHILD or worse: nothing left to wait for or to signal.
                reaped = true; exitStatus = 1 << 8
                return exitStatus
            }
        }

        /// Python is gone: the helper hears so now, not at process exit.
        func endHelper() {
            lock.lock(); defer { lock.unlock() }
            if helperFD >= 0 { shutdown(helperFD, SHUT_RDWR) }
        }

        /// One frame to the child's stdin, written in nonblocking pieces so
        /// that a stalled child can never hold this lock against abort().
        func writeChild(_ object: [String: Any]) -> Bool {
            guard var data = try? JSONSerialization.data(withJSONObject: object) else { return false }
            data.append(0x0A)
            var sent = 0
            while sent < data.count {
                lock.lock()
                guard !aborted, childIn >= 0 else { lock.unlock(); return false }
                let count = data.withUnsafeBytes { write(childIn, $0.baseAddress!.advanced(by: sent), data.count - sent) }
                let failure = errno
                lock.unlock()
                if count > 0 { sent += count; continue }
                if count < 0 && (failure == EAGAIN || failure == EINTR) { usleep(5_000); continue }
                return false
            }
            return true
        }

        /// The menu closed its input: helper traffic is revoked at once (an
        /// act being served included), Python reads EOF, and the run ends
        /// shortly whether or not Python does.
        func menuInputEnded() {
            lock.lock()
            revoked = true
            if helperFD >= 0 { shutdown(helperFD, SHUT_RDWR) }
            if childIn >= 0 { close(childIn); childIn = -1 }
            lock.unlock()
            DispatchQueue.global().asyncAfter(deadline: .now() + HaejoLive.menuEOFGraceSeconds) { [self] in
                lock.lock(); let done = reaped; lock.unlock()
                if !done { abort("menu_closed") }
            }
        }

        /// One whole frame to the menu, or none: a partial frame marks the
        /// output unusable, so nothing can be appended to it.
        func sendMenu(_ object: [String: Any], final: Bool = false) -> Bool {
            guard var data = try? JSONSerialization.data(withJSONObject: object) else { return false }
            data.append(0x0A)
            let patience: Double = final ? 1 : 5
            guard menuLock.lock(before: Date().addingTimeInterval(patience)) else { return false }
            let sent = sendMenuLocked(object, data, final: final, patience: patience)
            menuLock.unlock()
            flushPendingTerminal()
            return sent
        }

        /// Caller holds menuLock. A non-final frame is refused once the run is
        /// aborted, and a Python outcome claims its place in the same `lock`
        /// step, so exactly one of it and a spoken stop ends the run.
        private func sendMenuLocked(_ object: [String: Any], _ data: Data, final: Bool, patience: Double) -> Bool {
            guard menuWritable else { return false }
            if !final {
                lock.lock()
                guard !aborted else { lock.unlock(); return false }
                if let state = object["state"] as? String, state != "preview", state != "confirm" { outcomeClaimed = true }
                lock.unlock()
            }
            guard writeMenuLocked(data, patience: patience) else { return false }
            if final { menuWritable = false }
            return true
        }

        /// Write a spoken stop's terminal frame if one waits and menuLock is
        /// free now; never waits for the lock. Every menuLock holder calls this
        /// after unlocking, so a frame left by a stop that found the lock
        /// taken is written right after the frame that was in progress. A
        /// frame cut short earlier closed the output: nothing is appended.
        private func flushPendingTerminal() {
            lock.lock(); let waiting = pendingTerminal != nil; lock.unlock()
            guard waiting, menuLock.try() else { return }
            lock.lock(); let data = pendingTerminal; pendingTerminal = nil; lock.unlock()
            if let data {
                if menuWritable { _ = writeMenuLocked(data, patience: 1) }
                menuWritable = false
            }
            menuLock.unlock()
        }

        /// Caller holds menuLock and has checked menuWritable.
        private func writeMenuLocked(_ data: Data, patience: Double) -> Bool {
            let deadline = ProcessInfo.processInfo.systemUptime + patience
            var sent = 0
            while sent < data.count {
                let count = data.withUnsafeBytes { write(menuOut, $0.baseAddress!.advanced(by: sent), data.count - sent) }
                if count > 0 { sent += count; continue }
                if count < 0 && (errno == EAGAIN || errno == EINTR)
                    && ProcessInfo.processInfo.systemUptime < deadline { usleep(2_000); continue }
                menuWritable = false
                return false
            }
            return true
        }

        /// The person's spoken stop, taken here rather than queued behind
        /// Python. Revocation comes first and never waits on the menu: in one
        /// `lock` step the run is aborted, helper traffic revoked and the
        /// connection shut down, then EOF and SIGTERM go to Python. Only then
        /// the terminal frame — `stopped`/user_stop, or `unknown` once an act
        /// may have been written — is written if menuLock is free, else left
        /// for the current holder to write right after its frame (bounded by
        /// its own patience; a frame cut short closes the output and nothing
        /// is appended). false — nothing done — when Python's outcome already
        /// claimed the menu (delivered or being written): that stands and
        /// the frame goes to Python as before. true without a frame when the
        /// run was already aborted: that abort's frame is the terminal.
        func userStop() -> Bool {
            lock.lock()
            if aborted { lock.unlock(); return true }
            if outcomeClaimed { lock.unlock(); return false }
            aborted = true
            revoked = true
            if helperFD >= 0 { shutdown(helperFD, SHUT_RDWR) }
            let object: [String: Any] = ["epoch": epoch, "state": actName != nil ? "unknown" : "stopped",
                                         "reason": "user_stop"]
            if var data = try? JSONSerialization.data(withJSONObject: object) {
                data.append(0x0A)
                pendingTerminal = data
            }
            lock.unlock()
            stopChild()
            flushPendingTerminal()
            return true
        }

        /// Before the launcher exits: a stop's terminal frame still waiting
        /// gets its chance, for at most one more second of menu backpressure.
        func settleMenu() {
            lock.lock(); let waiting = pendingTerminal != nil; lock.unlock()
            guard waiting, menuLock.lock(before: Date().addingTimeInterval(1)) else { return }
            menuLock.unlock()
            flushPendingTerminal()
        }

        private func stopChild() {
            lock.lock()
            if childIn >= 0 { close(childIn); childIn = -1 }      // EOF first
            signalChildLocked(SIGTERM)
            lock.unlock()
            DispatchQueue.global().asyncAfter(deadline: .now() + HaejoLive.killGraceSeconds) { [self] in
                lock.lock(); signalChildLocked(SIGKILL); lock.unlock()
            }
        }

        /// Invalidate the epoch: helper traffic revoked and the connection
        /// shut down at once, EOF and SIGTERM to Python, then one static frame
        /// to the menu — `unknown` if an act may already have been sent.
        func abort(_ reason: String) {
            lock.lock()
            guard !aborted else { lock.unlock(); return }
            aborted = true
            revoked = true
            // shutdown, not close: the relay thread owns and closes the fd, and
            // a blocked read there returns at once instead of racing a reuse.
            if helperFD >= 0 { shutdown(helperFD, SHUT_RDWR) }
            let afterInput = actName != nil
            lock.unlock()
            stopChild()
            _ = sendMenu(["epoch": epoch, "state": afterInput ? "unknown" : "error", "reason": reason], final: true)
        }
    }

    /// Run one authenticated directive. Returns the exit status: Python's own,
    /// or 75 when the run was invalidated.
    static func run(_ directive: Directive, python: String, environment: [String: String],
                    connect: @escaping @Sendable () -> Int32?,
                    helperPeer: @escaping @Sendable (Int32) -> [String: Any]?,
                    menuIn: Int32 = 0, menuOut: Int32 = 1) -> Int32 {
        let state = Run(epoch: directive.epoch, menuOut: menuOut)
        // The menu (or the person) ending this run reaches the child through
        // us; the child gets these back at their defaults (SETSIGDEF below).
        // A stop that arrived during startup ends the run before Python exists.
        guard StopLatch.shared.arm(),
              StopLatch.shared.register({ state.abort("terminated") }) else { return 75 }

        // Our input blocks; our output never blocks a lock holder.
        let inputFlags = fcntl(menuIn, F_GETFL), outputFlags = fcntl(menuOut, F_GETFL)
        guard inputFlags >= 0, outputFlags >= 0,
              fcntl(menuIn, F_SETFL, inputFlags & ~O_NONBLOCK) >= 0,
              fcntl(menuOut, F_SETFL, outputFlags | O_NONBLOCK) >= 0,
              fcntl(menuOut, F_SETNOSIGPIPE, 1) >= 0 else { return 1 }

        // Child-side ends are moved to 10+ so no dup2 below is ever a no-op.
        func high(_ fd: Int32) -> Int32 {
            let moved = fcntl(fd, F_DUPFD_CLOEXEC, 10)
            close(fd)
            return moved
        }
        var pair: [Int32] = [0, 0], input: [Int32] = [0, 0], output: [Int32] = [0, 0]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &pair) == 0 else { return 1 }
        guard pipe(&input) == 0 else { close(pair[0]); close(pair[1]); return 1 }
        guard pipe(&output) == 0 else { [pair[0], pair[1], input[0], input[1]].forEach { close($0) }; return 1 }
        let relayEnd = pair[0], childEnd = high(pair[1])
        let childStdin = high(input[0]), feed = input[1]
        let drain = output[0], childStdout = high(output[1])
        var noSigPipe: Int32 = 1
        for fd in [relayEnd, feed, drain] { _ = fcntl(fd, F_SETFD, FD_CLOEXEC) }
        let feedFlags = fcntl(feed, F_GETFL)
        guard childEnd >= 10, childStdin >= 10, childStdout >= 10, feedFlags >= 0,
              setsockopt(relayEnd, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size)) == 0,
              fcntl(feed, F_SETFL, feedFlags | O_NONBLOCK) >= 0, fcntl(feed, F_SETNOSIGPIPE, 1) >= 0 else {
            [relayEnd, childEnd, childStdin, feed, drain, childStdout].forEach { if $0 >= 0 { close($0) } }
            return 1
        }

        // Exactly fd 0/1/2/3 survive into Python (CLOEXEC_DEFAULT); nothing
        // of the menu's pipes does, so our end is Python's end too.
        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        posix_spawn_file_actions_adddup2(&actions, childStdin, 0)
        posix_spawn_file_actions_adddup2(&actions, childStdout, 1)
        if fcntl(2, F_GETFD) >= 0 {
            posix_spawn_file_actions_addinherit_np(&actions, 2)
        } else {
            posix_spawn_file_actions_addopen(&actions, 2, "/dev/null", O_WRONLY, 0)
        }
        posix_spawn_file_actions_adddup2(&actions, childEnd, 3)
        var attributes: posix_spawnattr_t?
        posix_spawnattr_init(&attributes)
        var defaults = sigset_t(), empty = sigset_t()
        sigemptyset(&defaults); sigemptyset(&empty)
        for number in [SIGTERM, SIGINT, SIGHUP, SIGPIPE] { sigaddset(&defaults, number) }
        posix_spawnattr_setsigdefault(&attributes, &defaults)
        posix_spawnattr_setsigmask(&attributes, &empty)
        posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK))

        var childEnvironment = environment
        childEnvironment["HAEJO_HELPER_FD"] = "3"
        childEnvironment["HAEJO_LIVE_EPOCH"] = directive.epoch
        let arguments = [python, "-I", "-B", "-m", "haejo.cli", "live", directive.bundle,
                         String(directive.pid), String(directive.windowID)]
        var cArguments = arguments.map { strdup($0) } + [nil]
        var cEnvironment = childEnvironment.map { strdup("\($0.key)=\($0.value)") } + [nil]
        var child: pid_t = 0
        let spawned = posix_spawn(&child, python, &actions, &attributes, &cArguments, &cEnvironment)
        posix_spawn_file_actions_destroy(&actions)
        posix_spawnattr_destroy(&attributes)
        cArguments.forEach { free($0) }; cEnvironment.forEach { free($0) }
        [childEnd, childStdin, childStdout].forEach { close($0) }
        guard spawned == 0 else {
            [relayEnd, feed, drain].forEach { close($0) }
            return 1
        }
        state.started(child: child, input: feed)
        // This directive's approval, witnessed here, never by Python alone.
        let consent = Consent()

        // Menu → Python.
        Thread {
            var buffer = Data()
            while true {
                switch HaejoLive.readLine(menuIn, &buffer, limit: HaejoLive.maxMenuFrameBytes) {
                case .line(let line):
                    guard let frame = HaejoLive.menuRequest(line, epoch: directive.epoch) else {
                        state.abort("menu_frame_refused"); return
                    }
                    // A whole spoken stop while Python is still busy with this
                    // directive — after an earlier final, or before any final
                    // while a preview waits on the helper (nothing can act
                    // then) — ends the run here, not after Python's reply. A
                    // first final with Python idle goes to Python unchanged.
                    if frame["type"] as? String == "final", HaejoLive.isStopText(frame["text"] as? String ?? ""),
                       consent.hasFinal || state.helperBusy {
                        consent.withhold()
                        if state.userStop() { return }
                    }
                    switch frame["type"] as? String {
                    case "partial"?, "final"?:
                        consent.noteSpeech(frame["type"] as? String ?? "")
                        if !state.writeChild(frame) { return }
                    case "confirm"?:
                        // A wrong, late or replayed token still reaches Python
                        // (which says token_invalid), but withholds for good.
                        let token = frame["token"] as? String ?? ""
                        let valid = consent.checkConfirm(token)
                        if !state.writeChild(frame) { consent.withhold(); return }
                        if valid { consent.approve(token) }
                    default:
                        if !state.writeChild(frame) { return }
                    }
                case .oversize:
                    state.abort("menu_frame_refused"); return
                case .end:
                    state.menuInputEnded(); return
                }
            }
        }.start()

        // Python → menu.
        let forwarded = DispatchSemaphore(value: 0)
        Thread {
            defer { close(drain); forwarded.signal() }
            var buffer = Data()
            while true {
                switch HaejoLive.readLine(drain, &buffer, limit: HaejoLive.maxReplyFrameBytes) {
                case .line(let line):
                    // A click's receipt is never observed here: after one,
                    // Python may say dispatched or unknown, never verified.
                    guard let frame = HaejoLive.pythonReply(line, epoch: directive.epoch),
                          !(frame["state"] as? String == "verified" && state.clickSent),
                          consent.replyAllowed(frame) else {
                        state.abort("python_frame_refused"); return
                    }
                    // Recorded before the write: the menu may answer at once.
                    // A failed write aborts the run below anyway.
                    if frame["state"] as? String == "confirm" { consent.noteCard(frame) }
                    if !state.sendMenu(frame) {
                        if !state.isAborted { state.abort("menu_unwritable") }
                        return
                    }
                case .oversize:
                    state.abort("python_frame_refused"); return
                case .end:
                    return
                }
            }
        }.start()

        // Python ↔ helper, through the live gate.
        Thread {
            let gate = Gate(directive, consent: consent)
            var fromChild = Data(), fromHelper = Data()
            var helperFD: Int32 = -1, helperGone = false
            func fail(_ code: String, _ effect: String) {
                state.helperCall(false)
                gate.close()
                if helperFD >= 0 { state.dropHelper(); helperFD = -1 }
                helperGone = true
                writeJSONLine(relayEnd, ["type": "error", "error": code, "effect": effect])
            }
            while let msg = readJSONLine(relayEnd, &fromChild) {
                let type = msg["type"] as? String ?? ""
                let decision = gate.admit(msg)
                guard case .forward(let request) = decision else {
                    // A static code only: nothing of the request is echoed.
                    // The gate is closed now; so is the helper connection.
                    var code = "rejected_by_launcher"
                    if case .refuse(let why) = decision { code = why }
                    if helperFD >= 0 { state.dropHelper(); helperFD = -1 }
                    helperGone = true
                    writeJSONLine(relayEnd, ["type": "error", "error": code, "effect": "not_started"])
                    continue
                }
                guard !helperGone, state.helperAllowed else {
                    fail("helper_unavailable", "not_started"); continue
                }
                state.helperCall(true)
                if helperFD < 0 {
                    guard let fd = connect() else { fail("helper_unavailable", "not_started"); continue }
                    guard state.adopt(helper: fd) else { close(fd); fail("helper_unavailable", "not_started"); continue }
                    helperFD = fd
                    // The helper proves it enforces live before anything of
                    // this directive reaches it.
                    writeJSONLine(fd, ["type": "ping"])
                    guard let pong = readJSONLine(fd, &fromHelper), pong["type"] as? String == "pong",
                          gate.accept(to: "ping", pong) else {
                        fail("helper_live_unavailable", "not_started"); continue
                    }
                }
                if type == "act" { state.noteAct((request["action"] as? [String: Any])?["name"] as? String ?? "act") }
                // A revocation after this point shuts the socket down, so the
                // write or the read below fails rather than reaching the helper.
                writeJSONLine(helperFD, request)
                guard let reply = readJSONLine(helperFD, &fromHelper) else {
                    // Sent, unanswered: may have happened. Never reconnected.
                    fail("helper_unavailable", "unknown"); continue
                }
                state.helperCall(false)
                guard gate.accept(to: type, reply) else {
                    fail("helper_live_unavailable", type == "act" ? "unknown" : "not_started"); continue
                }
                var answer = reply
                if type == "ping", reply["type"] as? String == "pong" {
                    if let peer = helperPeer(helperFD) { answer["helper_peer"] = peer }
                    answer["launcher_capabilities"] = gate.launcherCapabilities
                }
                writeJSONLine(relayEnd, answer)
            }
            if helperFD >= 0 { state.dropHelper() }
            close(relayEnd)
        }.start()

        DispatchQueue.global().asyncAfter(deadline: .now() + lifetimeSeconds) { state.abort("deadline") }

        var status: Int32 = 0
        while true {
            if let exited = state.reapIfExited() { status = exited; break }
            _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
        }
        state.endHelper()
        // Whatever Python wrote before it left still reaches the menu.
        _ = forwarded.wait(timeout: .now() + 1)
        state.settleMenu()
        if state.isAborted { return 75 }
        return (status & 0x7F) == 0 ? (status >> 8) & 0xFF : 1
    }
}

// MARK: Live tab watch
//
// A second, much smaller private mode for the same signed menu: "is the Safari
// tab I am about to forward still the one that was in front?". It is a pure
// relay of single bytes between the menu's private pipes and the signed
// helper's authenticated connection. No Python, no warm helper, no frames, no
// content: the helper answers with one byte, and that is all that crosses.
//
//   argv   [exe, "live-tab-watch", bundle, pid, windowID] — exactly; bundle is
//          com.apple.Safari or com.apple.SafariTechnologyPreview; pid and
//          window are positive canonical decimals. Admitted only with private
//          pipes and the signed menu as DIRECT parent (HaejoLive's own checks),
//          before anything is created. A first word of "live-tab-watch" in any
//          other shape is refused, never the ordinary CLI.
//   wire   menu 'B' -> helper 'B'; helper 'R' | 'U' -> menu. After 'R' only:
//          menu 'C' -> helper 'C'; helper 'Y' | 'N' | 'U' -> menu. Any other
//          byte from the helper, its silence or EOF becomes 'U', and so does
//          a helper byte that was already waiting before a request (an early
//          or stale answer is never relayed); any other byte from the menu,
//          or the menu's EOF, ends the run with nothing more sent — the menu
//          keeps its pipe open through the answer to 'C' (LiveSafariWatch
//          closes it only in finish), so EOF there is always a cancel. A
//          byte is never reflected.
//   time   a short wait for 'B', a short wait for each helper answer, and a
//          hard lifetime for the whole run (which bounds the wait for 'C').
enum HaejoLiveTabWatch {
    static let mode = "live-tab-watch"
    static let helperFlag = "--live-tab-watch"
    static let browsers: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]

    struct Directive: Sendable, Equatable {
        let bundle: String
        let pid: Int32
        let windowID: UInt32
    }

    struct Limits: Sendable {
        var begin: Double = 5
        var helper: Double = 15
        var lifetime: Double = 100
    }

    enum Admission: Equatable { case other, watch(Directive), refused }

    static let begin: UInt8 = 0x42, check: UInt8 = 0x43             // 'B' 'C'
    static let ready: UInt8 = 0x52, unavailable: UInt8 = 0x55       // 'R' 'U'
    static let same: UInt8 = 0x59, changed: UInt8 = 0x4E            // 'Y' 'N'

    static func classify(_ argv: [String]) -> Admission {
        let args = Array(argv.dropFirst())
        guard args.first == mode else { return .other }
        guard args.count == 4, browsers.contains(args[1]),
              let pid = HaejoLive.decimal(args[2], max: UInt64(Int32.max)),
              let window = HaejoLive.decimal(args[3], max: UInt64(UInt32.max)) else { return .refused }
        return .watch(Directive(bundle: args[1], pid: Int32(pid), windowID: UInt32(window)))
    }

    /// What follows ["--connect", rendezvous] when this mode starts the helper.
    static func helperArguments(_ directive: Directive) -> [String] {
        [helperFlag, directive.bundle, String(directive.pid), String(directive.windowID)]
    }

    static func admitOrExit(_ argv: [String]) -> Directive? {
        switch classify(argv) {
        case .other: return nil
        case .refused: HaejoLive.refuse(64, "live_tab_arguments_refused")
        case .watch(let directive):
            guard directive.pid > 1, directive.pid != getpid(), directive.pid != getppid() else {
                HaejoLive.refuse(64, "live_tab_arguments_refused")
            }
            if let why = HaejoLive.pipesProblem() { HaejoLive.refuse(77, why) }
            if let why = HaejoLive.parentProblem(requirement: HaejoLive.menuRequirement()) { HaejoLive.refuse(77, why) }
            guard HaejoLive.StopLatch.shared.arm() else { HaejoLive.refuse(71, "live_signals_unavailable") }
            return directive
        }
    }

    /// Set once a stop arrived; the main thread uses it to stop waiting.
    final class Flag: @unchecked Sendable {
        private let lock = NSLock()
        private var value = false
        var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
        func set() { lock.lock(); value = true; lock.unlock() }
    }

    enum Read: Equatable { case byte(UInt8), end, timeout, stopped }

    /// One byte from `fd` before `deadline` (uptime seconds). `watch` are
    /// descriptors whose readability (data, EOF or error) ends the wait as
    /// `.end`: the menu leaving while the helper thinks. `stop` is the
    /// self-pipe a signal writes to.
    static func readByte(_ fd: Int32, deadline: Double, watch: [Int32] = [], stop: Int32) -> Read {
        var fds = [pollfd(fd: fd, events: Int16(POLLIN), revents: 0),
                   pollfd(fd: stop, events: Int16(POLLIN), revents: 0)]
        fds += watch.map { pollfd(fd: $0, events: Int16(POLLIN), revents: 0) }
        while true {
            let remaining = deadline - ProcessInfo.processInfo.systemUptime
            if remaining <= 0 { return .timeout }
            for index in fds.indices { fds[index].revents = 0 }
            let rc = poll(&fds, nfds_t(fds.count), Int32(max(1, min(1000, remaining * 1000))))
            if rc < 0 { if errno == EINTR { continue }; return .end }
            if rc == 0 { continue }
            if fds[1].revents != 0 { return .stopped }
            if fds.dropFirst(2).contains(where: { $0.revents != 0 }) { return .end }
            if fds[0].revents != 0 {
                var byte: UInt8 = 0
                let count = read(fd, &byte, 1)
                if count == 1 { return .byte(byte) }
                if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
                return .end
            }
        }
    }

    static func writeByte(_ fd: Int32, _ byte: UInt8) -> Bool {
        var value = byte
        while true {
            let count = write(fd, &value, 1)
            if count == 1 { return true }
            if count < 0 && errno == EINTR { continue }
            return false
        }
    }

    /// One watch, synchronously. Returns 0 once a result byte reached the
    /// menu, 75 when it ended without one (cancel, stop, refusal, timeout).
    /// `connect` is called only after the menu's 'B' and returns an
    /// authenticated helper descriptor, which this function closes.
    static func run(connect: @escaping @Sendable () -> Int32?, stopped: Flag = Flag(),
                    limits: Limits = Limits(), menuIn: Int32 = 0, menuOut: Int32 = 1) -> Int32 {
        let started = ProcessInfo.processInfo.systemUptime
        let hardEnd = started + limits.lifetime
        var wake: [Int32] = [0, 0]
        guard pipe(&wake) == 0 else { return 75 }
        for fd in wake { _ = fcntl(fd, F_SETFD, FD_CLOEXEC) }
        _ = fcntl(wake[1], F_SETFL, O_NONBLOCK)
        // Kept open until exit: the stop handler may still run once after this
        // returns, and must never write into a descriptor number reused since.
        let wakeWrite = wake[1], stop = wake[0]
        guard HaejoLive.StopLatch.shared.arm(),
              HaejoLive.StopLatch.shared.register({
                  stopped.set()
                  var byte: UInt8 = 1
                  _ = write(wakeWrite, &byte, 1)
              }) else { stopped.set(); return 75 }
        defer { _ = HaejoLive.StopLatch.shared.register({}) }

        let outFlags = fcntl(menuOut, F_GETFL)
        guard outFlags >= 0, fcntl(menuOut, F_SETFL, outFlags | O_NONBLOCK) >= 0,
              fcntl(menuOut, F_SETNOSIGPIPE, 1) >= 0 else { return 75 }
        func soon(_ seconds: Double) -> Double { min(hardEnd, ProcessInfo.processInfo.systemUptime + seconds) }
        func toMenu(_ byte: UInt8) -> Int32 { writeByte(menuOut, byte) ? 0 : 75 }

        guard readByte(menuIn, deadline: soon(limits.begin), stop: stop) == .byte(begin) else { return 75 }
        guard let helper = connect() else {
            return stopped.isSet ? 75 : toMenu(unavailable)
        }
        defer { shutdown(helper, SHUT_RDWR); close(helper) }
        var noSigPipe: Int32 = 1
        _ = setsockopt(helper, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))
        if stopped.isSet { return 75 }

        /// The helper's one-byte answer to `request`, from `allowed` or 'U'.
        /// nil: the menu left or a stop arrived, so nothing more is sent.
        func ask(_ request: UInt8, _ allowed: Set<UInt8>) -> UInt8? {
            // A byte (or EOF) already waiting was not sent in answer to this
            // request: an early or extra byte, e.g. a stale answer queued
            // behind 'R'. It is never relayed, and the request is not sent.
            var early = pollfd(fd: helper, events: Int16(POLLIN), revents: 0)
            if poll(&early, 1, 0) != 0 { return unavailable }
            guard writeByte(helper, request) else { return unavailable }
            switch readByte(helper, deadline: soon(limits.helper), watch: [menuIn], stop: stop) {
            case .byte(let answer): return allowed.contains(answer) ? answer : unavailable
            case .timeout, .end:
                // `.end` covers both the helper's EOF and the menu leaving.
                var pending = pollfd(fd: menuIn, events: Int16(POLLIN), revents: 0)
                return poll(&pending, 1, 0) > 0 ? nil : unavailable
            case .stopped: return nil
            }
        }

        guard let first = ask(begin, [ready, unavailable]) else { return 75 }
        guard first == ready else { return toMenu(first) }
        guard writeByte(menuOut, ready) else { return 75 }
        guard readByte(menuIn, deadline: hardEnd, stop: stop) == .byte(check) else { return 75 }
        guard let result = ask(check, [same, changed, unavailable]) else { return 75 }
        return toMenu(result)
    }
}
// MARK: - End of live directive
