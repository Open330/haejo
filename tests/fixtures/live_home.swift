// Offscreen regression fixture for the first-class Haejo Live page in the
// main Haejo window (setup/ActivityCenter.swift built with -D HAEJO_LIVE).
// The window is never ordered front, the app never activates, and every Live
// hook is a local counter: nothing starts Live, opens a panel or sends.
//
// Usage: live_home <scratch-root> [render-dir]
// With a render dir, PNGs of each mode/size/appearance are written there.
import AppKit

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let arguments = CommandLine.arguments
let root = URL(fileURLWithPath: arguments[1])
let renderDirectory: URL? = arguments.count > 2 && !arguments[2].isEmpty ? URL(fileURLWithPath: arguments[2]) : nil

func check(_ ok: Bool, _ message: @autoclosure () -> String, line: Int = #line) {
    if !ok {
        FileHandle.standardError.write(Data("live-home check failed (line \(line)): \(message())\n".utf8))
        exit(1)
    }
}

typealias LiveSummary = (available: Bool, pinned: Bool, questions: Bool, save: Bool, tasks: Bool)
let modes: [(String, LiveSummary)] = [
    ("unpinned", (true, false, false, false, false)),
    ("pinned", (true, true, false, false, false)),
    ("on", (true, true, true, true, true)),
    ("unavailable", (false, false, false, false, false)),
]

final class Probe {
    var starts = 0
    var agents = 0
    var drafts: [String] = []
    var summaryReads = 0
    var accept = true
    var summary: LiveSummary? = (true, false, false, false, false)
}
let probe = Probe()

let center = ActivityCenter(store: ActivityStore(root: root), refreshAutomatically: false)
let window = center.window!
let contentView = window.contentView!

// The exact surface the app wires. presentLive() is referenced, never called:
// it brings the window forward, which this offscreen check must not do.
let present: () -> Void = center.presentLive
_ = present
center.onStartLive = { probe.starts += 1 }
center.onOpenAgent = { probe.agents += 1 }
center.onRequestAgentDraft = { text in probe.drafts.append(text); return probe.accept }
center.liveSummary = { probe.summaryReads += 1; return probe.summary ?? (false, false, false, false, false) }

func descendants(_ view: NSView) -> [NSView] { [view] + view.subviews.flatMap(descendants) }
func find<T: NSView>(_ identifier: String, _ type: T.Type) -> T {
    let matches = descendants(contentView).filter { $0.accessibilityIdentifier() == identifier }
    check(matches.count == 1, "\(identifier): expected exactly one view, found \(matches.count)")
    guard let match = matches[0] as? T else { check(false, "\(identifier) is \(Swift.type(of: matches[0])), not \(T.self)"); fatalError() }
    return match
}
func shown(_ view: NSView) -> Bool {
    var current: NSView? = view
    while let v = current { if v.isHidden { return false }; current = v.superview }
    return true
}
func fire(_ button: NSButton) {
    // Calls the action directly, bypassing isEnabled, to prove the handler
    // itself guards (a disabled look alone is not a guard).
    guard let action = button.action else { return }
    NSApp.sendAction(action, to: button.target, from: button)
}
func noActivation(_ context: String) {
    check(!window.isVisible, "\(context): the Haejo window was shown")
    check(!window.isKeyWindow && !window.isMainWindow, "\(context): the Haejo window took focus")
    check(!NSApp.isActive, "\(context): the app activated")
}

let navigation = find("haejo.activity.live", NSButton.self)
let historyNavigation = find("haejo.activity.history", NSButton.self)
let start = find("haejo.live.start", NSButton.self)
let agent = find("haejo.live.agent", NSButton.self)
let input = find("haejo.live.input", NSTextField.self)
let draft = find("haejo.live.draft", NSButton.self)

// The page container: the ancestor of the start button pinned into the
// content area (contentView -> content -> page).
var pageView: NSView = start
while let parent = pageView.superview, parent.superview !== contentView { pageView = parent }
check(pageView.superview?.superview === contentView, "Live page is not a page of the main window content area")
for control in [start, agent, input, draft] as [NSView] { check(control.isDescendant(of: pageView), "control outside the Live page") }

func type(_ text: String) {
    input.stringValue = text
    NotificationCenter.default.post(name: NSControl.textDidChangeNotification, object: input)
}
func pageTexts() -> [String] {
    var texts: [String] = []
    for view in descendants(pageView) where shown(view) {
        if let button = view as? NSButton { if !button.title.isEmpty { texts.append(button.title) } }
        else if let field = view as? NSTextField, field !== input { if !field.stringValue.isEmpty { texts.append(field.stringValue) } }
    }
    return texts
}
func noCallbacks(_ context: String) {
    check(probe.starts == 0 && probe.agents == 0 && probe.drafts.isEmpty,
          "\(context): eager callback starts=\(probe.starts) agents=\(probe.agents) drafts=\(probe.drafts.count)")
}

// MARK: navigation, select, reopen — never eager, never activating
check(!navigation.title.isEmpty && navigation.image != nil, "Live navigation needs a visible title and icon")
check(shown(navigation), "Live navigation is hidden")
historyNavigation.performClick(nil)
check(!center.showingLivePage && !shown(pageView), "history did not leave the Live page")
let readsBeforeClick = probe.summaryReads
navigation.performClick(nil)
check(center.showingLivePage, "clicking Live navigation did not show the Live page")
check(navigation.state == .on && historyNavigation.state == .off, "navigation selection state is ambiguous")
check(shown(pageView) && shown(start) && shown(agent) && shown(input) && shown(draft), "Live controls not shown on the Live page")
check(probe.summaryReads > readsBeforeClick, "visiting the Live page did not read the current Live settings")
noCallbacks("navigation"); noActivation("navigation")

historyNavigation.performClick(nil)
check(!center.showingLivePage && !shown(pageView) && navigation.state == .off, "leaving the Live page left it selected")
let readsBeforeSelect = probe.summaryReads
center.selectLivePage()
check(center.showingLivePage && shown(pageView) && navigation.state == .on, "selectLivePage did not select the Live page")
check(probe.summaryReads > readsBeforeSelect, "reopening did not re-read the Live settings")
noActivation("selectLivePage")
center.refreshLivePage(); center.refreshLivePage()
center.selectLivePage()
noCallbacks("select/refresh/reopen"); noActivation("refreshLivePage")

// MARK: available: start / agent call back exactly once, nothing else
probe.summary = modes[0].1; center.refreshLivePage()
check(start.isEnabled && agent.isEnabled, "Live available but start/agent disabled")
check(input.isEnabled && input.isEditable, "request field not editable while Live is available")
check(!input.placeholderString.isNilOrEmpty || !(input.accessibilityLabel() ?? "").isEmpty, "request field has no placeholder or label")
check(input.stringValue.isEmpty, "request field prefilled")

type(""); fire(draft)
type("   \n\t "); fire(draft)
check(probe.drafts.isEmpty, "empty/whitespace request reached the draft hook")
check(!draft.isEnabled, "draft button enabled for an empty request")
noCallbacks("empty draft")

start.performClick(nil)
check(probe.starts == 1 && probe.agents == 0 && probe.drafts.isEmpty, "start: starts=\(probe.starts) agents=\(probe.agents)")
noActivation("start Live")
check(center.showingLivePage, "starting Live navigated away")
agent.performClick(nil)
check(probe.starts == 1 && probe.agents == 1 && probe.drafts.isEmpty, "agent: starts=\(probe.starts) agents=\(probe.agents)")
noActivation("open agent")

// MARK: draft: review only, trimmed text, busy keeps the text
let request = "다음 회의 메일 초안 써 줘"
type("  \(request) ")
check(draft.isEnabled, "draft button not enabled for a nonempty request")
probe.accept = true
draft.performClick(nil)
check(probe.drafts.count == 1, "draft hook calls: \(probe.drafts.count)")
check(probe.drafts[0].trimmingCharacters(in: .whitespacesAndNewlines) == request, "draft text changed: \(probe.drafts[0])")
check(probe.starts == 1 && probe.agents == 1, "draft also started Live or opened the agent directly")
noActivation("draft accepted")

let busyRequest = "보고서 요약 부탁해"
type(busyRequest)
let textsBeforeBusy = pageTexts()
probe.accept = false
draft.performClick(nil)
check(probe.drafts.count == 2, "busy draft not offered once: \(probe.drafts.count)")
check(input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines) == busyRequest, "busy panel discarded the typed request: '\(input.stringValue)'")
check(pageTexts() != textsBeforeBusy, "busy refusal shows no message to the person")
check(probe.starts == 1 && probe.agents == 1, "busy draft fell through to another action")
noActivation("draft busy")

let hook = center.onRequestAgentDraft
center.onRequestAgentDraft = nil
type(busyRequest); draft.performClick(nil); fire(draft)
check(input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines) == busyRequest, "unwired draft discarded the typed request")
center.onRequestAgentDraft = hook
check(probe.drafts.count == 2, "unwired draft reached the old hook")

// MARK: unavailable guards: disabled and guarded in the handlers
let counts = (probe.starts, probe.agents, probe.drafts.count)
func unchanged(_ context: String) {
    check((probe.starts, probe.agents, probe.drafts.count) == counts,
          "\(context): unavailable Live still ran a hook starts=\(probe.starts) agents=\(probe.agents) drafts=\(probe.drafts.count)")
}
probe.summary = modes[3].1; center.refreshLivePage()
check(!start.isEnabled, "start enabled while Live is unavailable")
type("메일 보내 줘")
start.performClick(nil); agent.performClick(nil); draft.performClick(nil)
fire(start); fire(agent); fire(draft)
unchanged("unavailable")
let summaryHook = center.liveSummary
center.liveSummary = nil; center.refreshLivePage()
check(!start.isEnabled, "start enabled with no Live settings hook")
fire(start); fire(agent); fire(draft)
unchanged("nil summary hook")
center.liveSummary = summaryHook
// Settings are re-read before each action: a page refreshed while available
// must not act after Live turned off.
probe.summary = modes[0].1; center.refreshLivePage()
check(start.isEnabled, "start not re-enabled when Live is available again")
probe.summary = modes[3].1
fire(start); fire(agent); fire(draft)
unchanged("stale available page")
noActivation("unavailable")

// MARK: privacy: typed requests are dropped on sleep
probe.summary = modes[0].1; center.refreshLivePage()
type("개인 메모 정리해 줘")
NSWorkspace.shared.notificationCenter.post(name: NSWorkspace.willSleepNotification, object: NSWorkspace.shared)
check(input.stringValue.isEmpty, "typed request survived sleep")
unchanged("sleep")

// MARK: the agent panel's own setting change refreshes an open Live page only
// (that panel is nonactivating, so the window never becomes key to re-read).
let settings = find("haejo.live.settings", NSButton.self)
let summaryLabel = find("haejo.live.summary", NSTextField.self)
check(settings.title.contains("에이전트 패널"), "settings button does not say it opens the agent panel: \(settings.title)")
check((settings.accessibilityHelp() ?? "").contains("에이전트 패널"), "settings button help does not name the agent panel")
probe.summary = modes[0].1; center.refreshLivePage()
check(summaryLabel.stringValue.contains("기본으로 정하기") && summaryLabel.stringValue.contains("에이전트 패널"),
      "unpinned notice does not tell how to pick a default: \(summaryLabel.stringValue)")
type("내 메모")
let textsUnpinned = pageTexts()
probe.summary = modes[1].1
let readsBeforeChange = probe.summaryReads
center.liveSettingsChanged()
check(probe.summaryReads == readsBeforeChange + 1, "open Live page did not re-read once after a panel change")
check(pageTexts() != textsUnpinned, "open Live page stayed stale after a pin change")
check(summaryLabel.stringValue.contains("에이전트 패널"), "pinned notice does not say where settings live")
check(input.stringValue == "내 메모", "a settings change touched the typed request")
probe.summary = modes[2].1; center.liveSettingsChanged()
check(summaryLabel.stringValue.contains("에이전트 패널"), "quick-on notice does not say where settings live")
historyNavigation.performClick(nil)
let readsOffPage = probe.summaryReads
center.liveSettingsChanged()
check(probe.summaryReads == readsOffPage, "a settings change re-read while another page was selected")
center.selectLivePage()
check(probe.summaryReads > readsOffPage, "the next visit did not read the changed settings")
type("")
unchanged("settings change"); noActivation("settings change")

// MARK: typed drafts carry no screen: examples never point at this screen or document
for chip in descendants(pageView).compactMap({ $0 as? NSButton }) where chip.accessibilityIdentifier().hasPrefix("haejo.live.example.") {
    for scoped in ["이 화면", "이 문서", "이 창", "지금 화면"] {
        check(!chip.title.contains(scoped), "example implies screen context: \(chip.title)")
    }
}
check(pageTexts().contains { $0.contains("라이브 시작") && $0.contains("창") },
      "page does not direct window-context requests to Live start")

// MARK: each mode reads distinctly, labels are user-facing
var seen: [String: [String]] = [:]
for (name, summary) in modes {
    probe.summary = summary; center.refreshLivePage()
    let texts = pageTexts()
    check(!texts.isEmpty, "\(name): Live page has no text")
    for text in texts {
        for leak in ["haejo.", "Optional(", "nil", "true", "false", "_", "\\(", "%@"] {
            check(!text.contains(leak), "\(name): developer text on the page: \(text)")
        }
    }
    for (other, otherTexts) in seen { check(otherTexts != texts, "modes \(other) and \(name) look identical: \(texts)") }
    seen[name] = texts
}
for control in [navigation, start, agent, draft] {
    check(!control.title.isEmpty || !(control.accessibilityLabel() ?? "").isEmpty, "\(control.accessibilityIdentifier()) has no label")
}

// MARK: layout at both window sizes in light and dark; optional PNGs
func rect(_ view: NSView) -> NSRect { view.convert(view.bounds, to: contentView) }
let sidebarEdge: CGFloat = 208
let previousAppearance = NSApp.appearance
for (appearanceName, appearance) in [("light", NSAppearance.Name.aqua), ("dark", .darkAqua)] {
    NSApp.appearance = NSAppearance(named: appearance)
    for size in [NSSize(width: 900, height: 600), NSSize(width: 1060, height: 700)] {
        window.setContentSize(size)
        for (name, summary) in modes {
            probe.summary = summary; center.selectLivePage()
            contentView.layoutSubtreeIfNeeded()
            let where_ = "\(name) \(Int(size.width))x\(Int(size.height)) \(appearanceName)"
            check(abs(contentView.bounds.width - size.width) < 1 && abs(contentView.bounds.height - size.height) < 1, "\(where_): window size \(contentView.bounds.size)")
            let primary: [NSView] = [start, agent, input, draft]
            for control in primary + [navigation] {
                let frame = rect(control)
                let id = control.accessibilityIdentifier()
                check(shown(control), "\(where_): \(id) hidden")
                check(frame.width > 1 && frame.height > 1, "\(where_): \(id) collapsed \(frame)")
                check(!control.hasAmbiguousLayout, "\(where_): \(id) has ambiguous layout")
                var visible = contentView.bounds
                if let scroll = control.enclosingScrollView { visible = scroll.convert(scroll.contentView.documentVisibleRect, from: scroll.contentView).intersection(rect(scroll)) }
                check(visible.insetBy(dx: -0.5, dy: -0.5).contains(frame), "\(where_): \(id) clipped \(frame) outside \(visible)")
                if let button = control as? NSButton {
                    let need = button.intrinsicContentSize
                    check(need.width <= frame.width + 1 && need.height <= frame.height + 1, "\(where_): \(id) title clipped, needs \(need) has \(frame.size)")
                }
            }
            for control in primary { check(rect(control).minX >= sidebarEdge - 0.5, "\(where_): \(control.accessibilityIdentifier()) under the sidebar") }
            check(rect(input).width >= 200, "\(where_): request field too narrow \(rect(input).width)")
            for (i, a) in primary.enumerated() {
                for b in primary[(i + 1)...] {
                    check(!rect(a).insetBy(dx: 0.5, dy: 0.5).intersects(rect(b).insetBy(dx: 0.5, dy: 0.5)),
                          "\(where_): \(a.accessibilityIdentifier()) overlaps \(b.accessibilityIdentifier())")
                }
            }
            for view in descendants(pageView) where shown(view) {
                guard let field = view as? NSTextField, field !== input, !field.stringValue.isEmpty else { continue }
                let frame = rect(field)
                check(frame.minX >= sidebarEdge - 0.5 && frame.maxX <= contentView.bounds.maxX + 0.5, "\(where_): '\(field.stringValue)' runs off the page \(frame)")
                if field.enclosingScrollView == nil {
                    check(frame.minY >= -0.5 && frame.maxY <= contentView.bounds.maxY + 0.5, "\(where_): '\(field.stringValue)' cut off vertically \(frame)")
                }
                let cell = field.cell!
                if cell.wraps && field.maximumNumberOfLines != 1 {
                    let need = cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: field.bounds.width, height: .greatestFiniteMagnitude)).height
                    check(need <= field.bounds.height + 1.5, "\(where_): '\(field.stringValue)' clipped, needs height \(need) has \(field.bounds.height)")
                } else {
                    let need = field.intrinsicContentSize.width
                    check(need <= field.bounds.width + 1, "\(where_): '\(field.stringValue)' truncated, needs width \(need) has \(field.bounds.width)")
                }
            }
            func redraw(_ v: NSView) { v.needsDisplay = true; v.displayIfNeeded(); v.subviews.forEach(redraw) }
            redraw(contentView)
            guard let bitmap = contentView.bitmapImageRepForCachingDisplay(in: contentView.bounds) else { check(false, "\(where_): no bitmap"); fatalError() }
            contentView.cacheDisplay(in: contentView.bounds, to: bitmap)
            check(bitmap.pixelsWide >= Int(size.width) && bitmap.pixelsHigh >= Int(size.height), "\(where_): bitmap \(bitmap.pixelsWide)x\(bitmap.pixelsHigh)")
            if let directory = renderDirectory {
                try! FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
                let file = directory.appendingPathComponent("live-home-\(name)-\(Int(size.width))x\(Int(size.height))-\(appearanceName).png")
                try! bitmap.representation(using: .png, properties: [:])!.write(to: file)
            }
            noActivation(where_)
        }
    }
}
NSApp.appearance = previousAppearance
check(probe.starts == counts.0 && probe.agents == counts.1 && probe.drafts.count == counts.2, "layout pass ran a hook")
print("live-home-pass")

extension Optional where Wrapped == String {
    var isNilOrEmpty: Bool { self?.isEmpty ?? true }
}
