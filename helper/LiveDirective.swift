// Haejo Live v1, helper side (shared contract 2026-12-16, Tend review 2).
//
// One live directive is one launcher process and one helper connection, bound
// to a fresh epoch the launcher injects (`live_epoch`, `live_pid`) on every
// observe/act it forwards. Python adds only `live_binding` on its single act.
//
// What lives here is the part that can be checked without a screen: the wire
// validation, the per-connection state machine, which observed elements are
// eligible, the binding hash, the snapshot sent back, and the one dispatch
// with its rechecks. HaejoHelper.swift wires it to the AX tree, the window
// scope, the approval gate and the stop. Nothing here logs; labels and values
// leave only in the reply on the private channel.

import Foundation
import CryptoKit
import CoreGraphics
import ApplicationServices
import Darwin

// MARK: - Wire values

enum HaejoLive {
    static let fieldKeys: Set<String> = ["live_epoch", "live_pid", "live_binding"]
    static let maxItems = 200
    static let maxLabelCharacters = 120
    static let maxIdentifierCharacters = 128
    static let maxDigits = 12
    static let maxValueCharacters = 32
    /// Elements whose eligibility needs more than the one batched read (web
    /// context, settable value, actions). More than this: incomplete.
    static let maxCandidates = 16
    /// A directive's connection serves live requests this long at most:
    /// recording 70 + request 30 + card 30 + result 30 + slack (menu 165,
    /// Python 170, launcher outer 180).
    static let directiveSeconds: Double = 170
    /// Reading every element's metadata for one snapshot.
    static let readSeconds: Double = 2
    /// Reading the bound element (and its pair) again before an input.
    static let recheckSeconds: Double = 1
    static let maxFrameMagnitude: CGFloat = 1_000_000
    /// Wire limits shared with the launcher, Python and the menu.
    static let maxWireSize = 100_000
    static let maxWireLabelBytes = 512
    static let maxObsIDBytes = 128
    /// Submission is only for the owned local expense fixture in Safari.
    static let fixtureBundle = "com.apple.Safari"
    /// Roles an item may have. Secure fields are never items.
    static let usableRoles: Set<String> = [
        "AXButton", "AXTextField", "AXTextArea", "AXSearchField", "AXCheckBox",
        "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXComboBox", "AXLink",
    ]
    /// Keys a live observe/act may carry as it reaches the helper. The session
    /// keys are taken off by ParallelSession before `handle`.
    static let sessionKeys: Set<String> = ["task_id", "invocation_id", "lease_wait_seconds"]
    static let observeKeys: Set<String> = ["type", "target", "window_scope_id", "require_window", "window_identity"]
    static let actKeys: Set<String> = ["type", "target", "obs_id", "action", "window_scope_id", "click_deadline_uptime", "expect"]

    static func isDigit(_ b: UInt8) -> Bool { (0x30...0x39).contains(b) }
    static func isLowerAlnum(_ b: UInt8) -> Bool { isDigit(b) || (0x61...0x7a).contains(b) }

    static func lowerHex(_ raw: Any?, count: Int) -> String? {
        guard let text = raw as? String, text.utf8.count == count,
              text.utf8.allSatisfy({ isDigit($0) || (0x61...0x66).contains($0) }) else { return nil }
        return text
    }
    static func epoch(_ raw: Any?) -> String? { lowerHex(raw, count: 32) }
    static func binding(_ raw: Any?) -> String? { lowerHex(raw, count: 64) }

    /// A JSON integer (not a boolean, not fractional).
    static func wholeNumber(_ raw: Any?) -> Int? {
        guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              !CFNumberIsFloatType(unsafeBitCast(number, to: CFNumber.self)) else { return nil }
        let value = number.int64Value
        guard NSNumber(value: value) == number else { return nil }
        return Int(value)
    }

    /// The only text a live act may write: 1...12 ASCII digits, positive,
    /// canonical (no leading zero).
    static func positiveDigits(_ raw: Any?) -> String? {
        guard let text = raw as? String, (1...maxDigits).contains(text.utf8.count),
              text.utf8.allSatisfy(isDigit), text.utf8.first != 0x30 else { return nil }
        return text
    }

    /// A field's current value as an amount: empty, or ASCII digits.
    static func currentAmount(_ value: String?) -> String? {
        guard let value, value.utf8.count <= maxDigits, value.utf8.allSatisfy(isDigit) else { return nil }
        return value
    }

    static func isAmountLabel(_ label: String) -> Bool {
        label.contains("금액") || label.range(of: "amount", options: [.caseInsensitive]) != nil
    }
    static func isSubmitLabel(_ label: String) -> Bool {
        let trimmed = label.trimmingCharacters(in: .whitespaces)
        return trimmed == "제출" || trimmed.caseInsensitiveCompare("Submit") == .orderedSame
    }

    /// A label the person can read the same way twice: short, not empty,
    /// not a number, no control, format (bidi), private or unassigned scalars.
    static func stableLabel(_ label: String) -> Bool {
        let trimmed = label.trimmingCharacters(in: .whitespaces)
        guard !trimmed.isEmpty, label.count <= maxLabelCharacters, label.utf8.count <= maxWireLabelBytes,
              !trimmed.utf8.allSatisfy(isDigit) else { return false }
        return !label.unicodeScalars.contains {
            switch $0.properties.generalCategory {
            case .control, .format, .privateUse, .unassigned, .surrogate, .lineSeparator, .paragraphSeparator: return true
            default: return false
            }
        }
    }

    /// An identifier an author wrote, not one a framework generated
    /// (`_NS:8`, `:r1:`, `ember123`, `a3f9c2d1e5`).
    static func stableIdentifier(_ identifier: String) -> Bool {
        if fixture(identifier) != nil { return true }
        let bytes = Array(identifier.utf8)
        guard (1...maxIdentifierCharacters).contains(bytes.count),
              bytes.allSatisfy({ isDigit($0) || (0x41...0x5a).contains($0) || (0x61...0x7a).contains($0) || [0x2d, 0x5f, 0x2e].contains($0) }),
              (0x41...0x5a).contains(bytes[0]) || (0x61...0x7a).contains(bytes[0]) else { return false }
        var run = 0
        for b in bytes {
            run = isDigit(b) ? run + 1 : 0
            if run >= 5 { return false }
        }
        for segment in identifier.split(whereSeparator: { "-_.".contains($0) }) where segment.count >= 8 {
            if segment.contains(where: \.isNumber) && segment.contains(where: \.isLetter) { return false }
        }
        return true
    }

    enum FixturePart: String { case amount, submit }
    /// `haejo-live-<key>-amount` / `haejo-live-<key>-submit`, key [a-z0-9]{1,32}.
    static func fixture(_ identifier: String) -> (key: String, part: FixturePart)? {
        let prefix = Array("haejo-live-".utf8)
        let bytes = Array(identifier.utf8)
        guard bytes.starts(with: prefix) else { return nil }
        for part in [FixturePart.amount, .submit] {
            let suffix = Array(("-" + part.rawValue).utf8)
            guard bytes.count > prefix.count + suffix.count, Array(bytes.suffix(suffix.count)) == suffix else { continue }
            let key = bytes[prefix.count..<(bytes.count - suffix.count)]
            guard (1...32).contains(key.count), key.allSatisfy(isLowerAlnum) else { return nil }
            return (String(decoding: key, as: UTF8.self), part)
        }
        return nil
    }

    /// Exactly `http://127.0.0.1:<port>/expense`, port 1024...65535 written
    /// canonically. Compared as bytes: no userinfo, query, fragment, other
    /// host spelling, scheme case or trailing anything.
    static func fixturePage(_ url: String) -> Bool {
        let prefix = Array("http://127.0.0.1:".utf8), suffix = Array("/expense".utf8)
        let bytes = Array(url.utf8)
        guard bytes.count > prefix.count + suffix.count, bytes.starts(with: prefix),
              Array(bytes.suffix(suffix.count)) == suffix else { return false }
        let port = bytes[prefix.count..<(bytes.count - suffix.count)]
        guard (4...5).contains(port.count), port.allSatisfy(isDigit), port.first != 0x30,
              let number = Int(String(decoding: port, as: UTF8.self)) else { return false }
        return (1024...65535).contains(number)
    }

    /// The page a web amount field belongs to, bound as read: printable ASCII,
    /// http(s) or file, no credentials. Anything else: no write.
    static func boundPage(_ raw: String?) -> String? {
        guard let raw, (1...2048).contains(raw.utf8.count), raw.utf8.allSatisfy({ (0x21...0x7e).contains($0) }),
              let parts = URLComponents(string: raw), let scheme = parts.scheme,
              ["http", "https", "file"].contains(scheme), parts.user == nil, parts.password == nil else { return nil }
        return raw
    }

    /// Finite, bounded, non-negative size: safe to round into Int.
    static func validFrame(_ frame: CGRect) -> Bool {
        let parts = [frame.origin.x, frame.origin.y, frame.size.width, frame.size.height]
        return parts.allSatisfy { $0.isFinite && abs($0) <= maxFrameMagnitude }
            && frame.size.width >= 0 && frame.size.height >= 0
    }

    static func rect(_ frame: CGRect?) -> [Int] {
        guard let frame, validFrame(frame) else { return [0, 0, 0, 0] }
        return [frame.origin.x, frame.origin.y, frame.size.width, frame.size.height].map { Int($0.rounded()) }
    }

    /// A frame as the wire accepts it, after rounding: |origin| <= 1,000,000
    /// and 0 < width, height <= 100,000. nil otherwise.
    static func wireRect(_ frame: CGRect?) -> [Int]? {
        guard let frame, validFrame(frame) else { return nil }
        let out = rect(frame)
        guard abs(out[0]) <= Int(maxFrameMagnitude), abs(out[1]) <= Int(maxFrameMagnitude),
              (1...maxWireSize).contains(out[2]), (1...maxWireSize).contains(out[3]) else { return nil }
        return out
    }

    /// An error code fit for the wire: ASCII lower snake case, 1...64.
    static func staticCode(_ raw: Any?) -> String? {
        guard let code = raw as? String, (1...64).contains(code.utf8.count),
              code.utf8.allSatisfy({ (0x61...0x7a).contains($0) || isDigit($0) || $0 == 0x5f }),
              let first = code.utf8.first, (0x61...0x7a).contains(first) else { return nil }
        return code
    }

    /// Bounded, single line, no control or format characters: local display only.
    static func display(_ text: String, limit: Int) -> String {
        let cleaned = String(String.UnicodeScalarView(text.unicodeScalars.map {
            switch $0.properties.generalCategory {
            case .control, .format, .lineSeparator, .paragraphSeparator: return " "
            default: return $0
            }
        }))
        var out = ""
        for character in cleaned.prefix(limit) {
            guard out.utf8.count + character.utf8.count <= maxWireLabelBytes else { break }
            out.append(character)
        }
        return out
    }

    static func refusal(_ code: String) -> [String: Any] {
        ["type": "error", "error": code, "effect": "not_started"]
    }

    /// As `axActionFailureEffect`: only "unsupported" proves nothing happened.
    static func failureEffect(_ error: AXError) -> String {
        error == .actionUnsupported ? "not_started" : "unknown"
    }
}

// MARK: - What was read from one element

struct HaejoLiveFacts: Equatable {
    var role = "", subrole = "", title = "", description = "", identifier = ""
    /// nil when absent or not a finite, bounded rectangle.
    var frame: CGRect? = nil
    var focused = false, enabled = false
    var valueSettable = false, pressable = false
    /// The raw AXValue string when short; nil when absent, not text or too long.
    var value: String? = nil
    /// Web content: inside an AXWebArea; that area has no web area above it;
    /// the area's identity (CFHash, 0 when none) and its AXURL as read.
    var web = false, webTopLevel = false
    var webArea = 0
    var page: String? = nil
    /// The path from this element to the application could not be read
    /// completely: neither web nor native is known, so nothing is eligible.
    var ancestryUnknown = false
    /// The part of the window this element can show in: every scroll area
    /// between it and the pinned window on the path already read, their
    /// frames intersected. `.none` when that path has no scroll area (or the
    /// element sits in a nested web frame, which is refused anyway).
    var viewport: HaejoLiveViewport = .none
    /// The viewport was read on a native path. Native and web clips are not
    /// interchangeable: a web element never carries a native clip, and a
    /// native element carries a viewport only with this set.
    var nativeViewport = false
    /// What the app's own hit test found at the element's sample points
    /// (`HaejoLiveOcclusion`). nil: never asked, which only a synthetic
    /// builder leaves; the live observation gives every candidate a verdict.
    /// Not hashed: asked again before every input.
    var hit: HaejoLiveHit.Verdict? = nil
    /// A candidate past the detail budget that `HaejoLiveOcclusion.observe`
    /// found wholly visible on a read path with every sample point shown: it
    /// may be listed in an incomplete snapshot for an exact read-only
    /// lookup, never bound, valued or numbered. Only that pass sets it.
    var recallShown = false
    /// An ordinary enabled button that `HaejoLiveOcclusion.proveWebDialogs`
    /// found inside an AXGroup of subrole AXApplicationDialog on a top-level
    /// web path, wholly visible with every `fullPoints` point showing it,
    /// while every same-named control in the window is affirmatively
    /// `.covered` (`HaejoLiveSnapshotBuilder.dialogCollisions`). Only that
    /// pass sets it. It proves nothing about AXModal, binds nothing, is never
    /// on the wire or hashed, and lets the builder keep this one label listed
    /// read-only in a Safari / Safari Technology Preview window that is in
    /// front and on screen; the covered twins stay withheld.
    var webDialog = false

    /// Baseline label: AXDescription, else AXTitle.
    var label: String { description.isEmpty ? title : description }
    var secure: Bool { subrole == "AXSecureTextField" || role == "AXSecureTextField" }
    /// Could become eligible: the only elements that get the extra reads.
    var candidate: Bool {
        (role == "AXTextField" && !secure && HaejoLive.isAmountLabel(label))
            || (role == "AXButton" && HaejoLive.fixture(identifier)?.part == .submit)
    }
}

/// What the path says about the element's visible area. `.unknown`: the
/// path has a scroll area whose frame could not be read in time, was not a
/// usable rectangle, or shares no usable area with the others; nothing there
/// is known to be visible.
enum HaejoLiveViewport: Equatable { case none, known(CGRect), unknown }

struct HaejoLiveScope: Equatable {
    var bundle: String
    var pid: Int32
    var start: Double
    var windowID: UInt32
    var windowFrame: CGRect
    /// Not hashed: read at the observation and again before the input.
    var frontPID: Int32 = 0
    var onScreen = false
    /// The pinned window is the app's focused (or, unreadable focus, main) window.
    var windowFront = false
    var frontmost: Bool { frontPID > 0 && frontPID == pid }
    /// The target app is in front and its pinned window is the one in front.
    var foreground: Bool { frontmost && windowFront }
}

enum HaejoLiveKind: String { case amount, submit, scroll }

struct HaejoLiveItem: Equatable {
    var index: Int
    var facts: HaejoLiveFacts
    var kind: HaejoLiveKind?
    var binding: String
    var value: String
    var pairedIndex: Int?
}

struct HaejoLiveSnapshot {
    var epoch: String
    var obsID: String
    var scope: HaejoLiveScope
    var complete: Bool
    var items: [HaejoLiveItem]
    /// Where the pointer was, for locate-only display. Never bound, never input.
    var pointer: CGPoint? = nil
    /// Set only by a private scroll observation (`HaejoLiveScroll`): no
    /// items, never complete, no pointer. Its binding serves `scroll_vertical` alone.
    var scroll: HaejoLiveScroll.Block? = nil

    func item(_ index: Int) -> HaejoLiveItem? { items.first { $0.index == index } }

    static func rect(_ frame: CGRect?) -> [Int] { HaejoLive.rect(frame) }

    /// The whole reply to a live observe: nothing of the ordinary observation
    /// but its id and target. A window frame the wire would reject: refused.
    func reply(target: String) -> [String: Any] {
        guard let wire else { return HaejoLive.refusal("live_window_frame_unavailable") }
        return ["type": "observation", "obs_id": obsID, "target": target, "live": wire]
    }

    /// The `live` key of an observation reply; nil when the window frame is
    /// not one the wire accepts.
    var wire: [String: Any]? {
        guard let windowFrame = HaejoLive.wireRect(scope.windowFrame) else { return nil }
        if let scroll { return HaejoLiveScroll.wire(self, block: scroll, windowFrame: windowFrame) }
        var out: [String: Any] = [
            "epoch": epoch, "pid": Int(scope.pid), "window_id": Int(scope.windowID),
            "window_frame": windowFrame, "complete": complete,
            "items": items.map { item -> [String: Any] in
                ["index": item.index, "role": item.facts.role,
                 "label": HaejoLive.display(item.facts.label, limit: HaejoLive.maxLabelCharacters),
                 "identifier": HaejoLive.display(item.facts.identifier, limit: HaejoLive.maxIdentifierCharacters),
                 "frame": HaejoLive.wireRect(item.facts.frame) ?? [], "focused": item.facts.focused,
                 "enabled": item.facts.enabled, "binding": item.binding, "value": item.value]
            }]
        if let pointer, let accepted = HaejoLivePointer.accept(pointer, window: scope.windowFrame) {
            out["pointer"] = [Double(accepted.x), Double(accepted.y)]
        }
        return out
    }
}

// MARK: - Eligibility and binding

enum HaejoLiveBinding {
    static func inside(_ frame: CGRect?, _ window: CGRect) -> Bool {
        guard HaejoLive.wireRect(frame) != nil, HaejoLive.wireRect(window) != nil, let frame else { return false }
        return window.insetBy(dx: -1, dy: -1).contains(frame)
    }

    /// The overlay's smallest ring (LiveOverlay `minimumSide`, live_screen
    /// `MIN_TARGET_SIDE`): a target with a shorter side, as read and before
    /// any rounding, is not one the person can see.
    static let minimumSide: CGFloat = 4

    /// Wholly inside the window, at least `minimumSide` on each side and,
    /// when the path showed the page's scroll area, wholly inside that too.
    /// A scroll area whose frame is unknown or not inside the window shows
    /// nothing as visible.
    static func visible(_ facts: HaejoLiveFacts, _ window: CGRect) -> Bool {
        guard let frame = facts.frame, frame.width >= minimumSide, frame.height >= minimumSide,
              inside(frame, window) else { return false }
        switch facts.viewport {
        case .none: return true
        case .unknown: return false
        case .known(let viewport): return inside(viewport, window) && inside(facts.frame, viewport)
        }
    }

    /// Nothing the app draws lies over the element where it was sampled.
    /// Unasked (nil) is left to the caller: only synthetic builders leave
    /// it, as the live observation gives every candidate and every listable
    /// ordinary control a verdict (`HaejoLiveOcclusion.observe`).
    static func unobstructed(_ facts: HaejoLiveFacts) -> Bool {
        facts.hit.map { $0 == .shown } ?? true
    }

    /// An ordinary control as far as its own checks go: a path that was
    /// read, wholly inside any scroll area on it, and not covered at its
    /// centre. Without those checks (none asked) it is judged by the window
    /// alone, as before.
    static func lookupShown(_ facts: HaejoLiveFacts, _ window: CGRect) -> Bool {
        guard !facts.ancestryUnknown, unobstructed(facts) else { return false }
        switch facts.viewport {
        case .none: return true
        case .unknown: return false
        case .known(let viewport): return inside(viewport, window) && inside(facts.frame, viewport)
        }
    }

    /// Web content must be the window's own page, its address bound. A
    /// native element has no page, and a viewport only as read natively.
    static func pageEvidence(_ facts: HaejoLiveFacts) -> Bool {
        guard !facts.ancestryUnknown else { return false }
        guard facts.web else {
            return facts.page == nil && facts.webArea == 0 && (facts.viewport != .none) == facts.nativeViewport
        }
        return !facts.nativeViewport && facts.webTopLevel && facts.webArea != 0 && HaejoLive.boundPage(facts.page) != nil
    }

    /// An amount field, judged on this element alone (uniqueness is the snapshot's).
    static func amountEligible(_ facts: HaejoLiveFacts, scope: HaejoLiveScope) -> Bool {
        facts.role == "AXTextField" && !facts.secure && facts.enabled && facts.valueSettable
            && HaejoLive.isAmountLabel(facts.label) && HaejoLive.stableLabel(facts.label)
            && HaejoLive.stableIdentifier(facts.identifier)
            && HaejoLive.currentAmount(facts.value) != nil && visible(facts, scope.windowFrame)
            && scope.onScreen && scope.foreground && pageEvidence(facts)
    }

    /// A fixture submit button, judged with its paired amount field: Safari
    /// in front, the window on screen, both on the same top-level page whose
    /// address is exactly the fixture's.
    static func submitEligible(_ facts: HaejoLiveFacts, paired: HaejoLiveFacts, scope: HaejoLiveScope) -> Bool {
        guard scope.bundle == HaejoLive.fixtureBundle, scope.foreground, scope.onScreen,
              facts.role == "AXButton", facts.enabled, facts.pressable, !facts.secure,
              HaejoLive.isSubmitLabel(facts.label), HaejoLive.stableLabel(facts.label),
              visible(facts, scope.windowFrame),
              let mine = HaejoLive.fixture(facts.identifier), mine.part == .submit,
              paired.identifier == "haejo-live-\(mine.key)-amount",
              amountEligible(paired, scope: scope),
              let amount = HaejoLive.currentAmount(paired.value), !amount.isEmpty,
              facts.web, paired.web, facts.webTopLevel, paired.webTopLevel,
              facts.webArea != 0, facts.webArea == paired.webArea,
              let page = facts.page, page == paired.page, HaejoLive.fixturePage(page) else { return false }
        return true
    }

    private static func fields(_ facts: HaejoLiveFacts, index: Int) -> [String] {
        let frame = HaejoLive.rect(facts.frame).map(String.init).joined(separator: ",")
        return [String(index), facts.role, facts.identifier, facts.label, frame, facts.value ?? "",
                facts.page ?? "", String(facts.webArea)]
    }

    static func hash(epoch: String, scope: HaejoLiveScope, kind: HaejoLiveKind, parts: [String]) -> String {
        let all = ["haejo-live-binding-v1", kind.rawValue, epoch, scope.bundle, String(scope.pid),
                   String(scope.start.bitPattern), String(scope.windowID)] + parts
        // Length-prefixed, so no two field lists encode alike.
        let encoded = all.map { "\($0.utf8.count):\($0)" }.joined(separator: "|")
        return SHA256.hash(data: Data(encoded.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    static func amount(epoch: String, scope: HaejoLiveScope, index: Int, facts: HaejoLiveFacts) -> String? {
        guard amountEligible(facts, scope: scope) else { return nil }
        return hash(epoch: epoch, scope: scope, kind: .amount, parts: fields(facts, index: index))
    }

    static func submit(epoch: String, scope: HaejoLiveScope, index: Int, facts: HaejoLiveFacts,
                       pairedIndex: Int, paired: HaejoLiveFacts) -> String? {
        guard submitEligible(facts, paired: paired, scope: scope) else { return nil }
        return hash(epoch: epoch, scope: scope, kind: .submit,
                    parts: fields(facts, index: index) + ["paired"] + fields(paired, index: pairedIndex))
    }
}

enum HaejoLiveSnapshotBuilder {
    /// `elements` is every element of the observation, by its index.
    /// `complete` is false when the observation or the read was partial.
    static func build(epoch: String, obsID: String, scope: HaejoLiveScope,
                      elements: [(index: Int, facts: HaejoLiveFacts)], complete readComplete: Bool) -> HaejoLiveSnapshot {
        var counts: [String: Int] = [:]
        var candidates = 0
        var ambiguous = false
        // Would-be targets the menu cannot judge from what reaches it.
        var unseen = Set<Int>()
        for element in elements {
            if !element.facts.identifier.isEmpty { counts[element.facts.identifier, default: 0] += 1 }
            if element.facts.candidate {
                candidates += 1
                // A would-be target that is not wholly inside the window or
                // its page's known visible area, is smaller than the overlay
                // can draw, or has no usable frame, or whose page could not
                // be established (or was never read, past the candidate
                // budget), is not "absent": leaving it out would renumber
                // the rows silently, so the snapshot is uncertain and binds
                // nothing. So is an amount field whose label, as the wire
                // carries it (cut to length, controls and format characters
                // replaced), no longer names an amount: the menu numbers rows
                // by that label and would not count it.
                // Covered, clipped by something the path did not show, or
                // not asked in time at any of its sample points: the same.
                // Past the budget: uncertain in every case. Listed (read-only,
                // no binding, no value) only when the overflow pass saw it
                // shown at every sample point; otherwise unseen as before.
                let over = candidates > HaejoLive.maxCandidates
                let recalled = over && candidates <= HaejoLive.maxCandidates + HaejoLiveOcclusion.recallCandidates
                    && element.facts.recallShown && element.facts.hit == .shown
                if over { ambiguous = true }
                if !HaejoLiveBinding.visible(element.facts, scope.windowFrame)
                    || !HaejoLiveBinding.unobstructed(element.facts)
                    || element.facts.ancestryUnknown || (over && !recalled)
                    || (element.facts.role == "AXTextField" && !HaejoLive.isAmountLabel(wireLabel(element.facts))) {
                    ambiguous = true
                    // Also outside the window, partly or wholly, or without a
                    // usable frame: no item, and its name still hides look-alikes.
                    unseen.insert(element.index)
                }
            }
        }
        // An ordinary control (no input can reach it) that its own checks
        // did not show: no item, and its name hides look-alikes as an unseen
        // target's does. Known clipped or covered (`.covered`), it numbers no
        // row and the rest still binds.
        let withheld = Set(elements.lazy.filter {
            !$0.facts.candidate && listable($0.facts, scope.windowFrame)
                && !HaejoLiveBinding.lookupShown($0.facts, scope.windowFrame)
        }.map(\.index))
        // One of them not examined, or examined on reads that did not all
        // answer (`.unknown`, never `.covered`): the visible set is not known
        // whole, so no row, order or place may be read from it. Uncertain,
        // nothing bound; the names shown stay for an exact read-only lookup.
        if elements.contains(where: {
            !$0.facts.candidate && $0.facts.hit == .unknown && listable($0.facts, scope.windowFrame)
        }) { ambiguous = true }
        // An unseen would-be target is no part of the visible excerpt either
        // (its wire frame alone could pass for visible), and neither is any
        // element a spoken name could confuse with it: a visible look-alike
        // is never located in its place.
        // One exception, read-only: a name whose only shown control is a
        // proven web dialog button (`webDialog`) in a Safari window in front
        // and on screen, on a read that completed, with every same-named
        // control in the window known covered. Its covered twins stay
        // withheld; an unseen would-be target's name always hides. The hidden
        // names stay whole (look-alike ambiguity unchanged): the exception is
        // only the exact element positions proven, never a name.
        let hidden = Set(elements.lazy.filter { unseen.contains($0.index) || withheld.contains($0.index) }
            .compactMap { element -> String? in
                let label = wireLabel(element.facts)
                return label.isEmpty ? nil : nameKey(label)
            })
        func hiddenLookalike(_ facts: HaejoLiveFacts) -> Bool {
            guard !hidden.isEmpty else { return false }
            let label = wireLabel(facts)
            return !label.isEmpty && hidden.contains(nameKey(label))
        }
        var dialogPositions = Set<Int>()
        if readComplete, webDialogBundles.contains(scope.bundle), scope.foreground, scope.onScreen,
           elements.contains(where: { $0.facts.webDialog }) {
            let unseenKeys = Set(elements.lazy.filter { unseen.contains($0.index) }.compactMap { element -> String? in
                let label = wireLabel(element.facts)
                return label.isEmpty ? nil : nameKey(label)
            })
            for position in dialogCollisions(elements, window: scope.windowFrame) {
                let element = elements[position]
                guard element.facts.webDialog, !element.facts.candidate, element.facts.hit == .shown,
                      !unseen.contains(element.index), !withheld.contains(element.index),
                      !unseenKeys.contains(nameKey(wireLabel(element.facts))) else { continue }
                dialogPositions.insert(position)
            }
        }
        let named = elements.enumerated().filter { position, element in
            listable(element.facts, scope.windowFrame) && !unseen.contains(element.index)
                && !withheld.contains(element.index)
                && (dialogPositions.contains(position) || !hiddenLookalike(element.facts))
        }.map(\.element)
        // A would-be target left out only as a look-alike would renumber the
        // rows silently: the snapshot is uncertain then, and binds nothing.
        if elements.contains(where: {
            $0.facts.candidate && !unseen.contains($0.index) && listable($0.facts, scope.windowFrame)
                && hiddenLookalike($0.facts)
        }) { ambiguous = true }
        let complete = readComplete && !ambiguous && candidates <= HaejoLive.maxCandidates
            && named.count <= HaejoLive.maxItems && HaejoLive.wireRect(scope.windowFrame) != nil
        var items = named.prefix(HaejoLive.maxItems).map {
            HaejoLiveItem(index: $0.index, facts: $0.facts, kind: nil, binding: "", value: "", pairedIndex: nil)
        }
        guard complete else {
            return HaejoLiveSnapshot(epoch: epoch, obsID: obsID, scope: scope, complete: false, items: items)
        }
        func unique(_ facts: HaejoLiveFacts) -> Bool { counts[facts.identifier] == 1 }
        var amounts: [String: Int] = [:]
        for i in items.indices where unique(items[i].facts) && !items[i].facts.recallShown {
            if let binding = HaejoLiveBinding.amount(epoch: epoch, scope: scope, index: items[i].index, facts: items[i].facts) {
                items[i].kind = .amount; items[i].binding = binding
                items[i].value = HaejoLive.currentAmount(items[i].facts.value) ?? ""
                amounts[items[i].facts.identifier] = i
            }
        }
        for i in items.indices where unique(items[i].facts) && items[i].kind == nil && !items[i].facts.recallShown {
            guard let fixture = HaejoLive.fixture(items[i].facts.identifier), fixture.part == .submit,
                  let p = amounts["haejo-live-\(fixture.key)-amount"],
                  let binding = HaejoLiveBinding.submit(epoch: epoch, scope: scope, index: items[i].index, facts: items[i].facts,
                                                        pairedIndex: items[p].index, paired: items[p].facts) else { continue }
            items[i].kind = .submit; items[i].binding = binding; items[i].pairedIndex = items[p].index
        }
        return HaejoLiveSnapshot(epoch: epoch, obsID: obsID, scope: scope, complete: true, items: items)
    }

    /// The only apps whose web dialog buttons `dialogCollisions` may keep listed.
    static let webDialogBundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]

    /// Positions in `elements` of each ordinary, enabled, listable AXButton
    /// that is the one control shown (`.shown`, wholly visible) under its
    /// name key while one or more other listable controls of that key are in
    /// the window, each wholly visible by geometry, its path read and its hit
    /// affirmatively `.covered`. Any would-be target of that key (anywhere),
    /// a second shown control (enabled or not), or a same-named listable
    /// control unasked, `.unknown`, clipped or with its path unknown refuses
    /// the key. Facts only, no reads; empty unless some ordinary control is
    /// `.covered`.
    static func dialogCollisions(_ elements: [(index: Int, facts: HaejoLiveFacts)], window: CGRect) -> [Int] {
        guard elements.contains(where: {
            !$0.facts.candidate && $0.facts.hit == .covered && listable($0.facts, window)
        }) else { return [] }
        var groups: [String: [Int]] = [:]
        for (position, element) in elements.enumerated() {
            let label = wireLabel(element.facts)
            guard !label.isEmpty else { continue }
            groups[nameKey(label), default: []].append(position)
        }
        var out: [Int] = []
        for members in groups.values where members.count > 1 {
            var shown: Int? = nil, twins = 0, refused = false
            for position in members {
                let facts = elements[position].facts
                if facts.candidate { refused = true; break }
                // Outside the window: never listed, never hides a name.
                guard listable(facts, window) else { continue }
                if facts.hit == .shown {
                    if shown != nil { refused = true; break }
                    shown = position
                } else if facts.hit == .covered, !facts.ancestryUnknown, HaejoLiveBinding.visible(facts, window) {
                    twins += 1
                } else {
                    refused = true; break
                }
            }
            guard !refused, twins > 0, let position = shown else { continue }
            let facts = elements[position].facts
            guard facts.role == "AXButton", facts.enabled, !facts.secure, !facts.ancestryUnknown,
                  HaejoLiveBinding.visible(facts, window), HaejoLiveBinding.lookupShown(facts, window) else { continue }
            out.append(position)
        }
        return out.sorted()
    }

    /// A control the excerpt could list: a usable role, not secure, named or
    /// identified, wholly inside the window.
    static func listable(_ facts: HaejoLiveFacts, _ window: CGRect) -> Bool {
        HaejoLive.usableRoles.contains(facts.role) && !facts.secure
            && !(facts.label.isEmpty && facts.identifier.isEmpty)
            && HaejoLiveBinding.inside(facts.frame, window)
    }

    /// The label exactly as the wire carries it.
    static func wireLabel(_ facts: HaejoLiveFacts) -> String {
        HaejoLive.display(facts.label, limit: HaejoLive.maxLabelCharacters)
    }

    /// Words a spoken name may carry or swap (live_screen `_NAME_SUFFIXES`,
    /// the field words of `_FIELD_ALIAS` and "금액", `_ALIASES`), longest first.
    private static let nameSuffixes = ["입력란", "입력칸", "버튼", "button", "금액", "칸"].map(skeleton)
    private static let nameAliases: [String: String] = Dictionary(uniqueKeysWithValues: [
        ("굵게", "bold"), ("볼드", "bold"), ("기울임", "italic"), ("기울임꼴", "italic"), ("이탤릭", "italic"),
        ("밑줄", "underline"), ("취소선", "strikethrough"), ("저장", "save"), ("취소", "cancel"),
        ("확인", "ok"), ("닫기", "close"), ("제출", "submit"), ("삭제", "delete"), ("추가", "add"),
        ("검색", "search"),
        // R3 names (live_screen `_ALIASES`): one key per group a single spoken name can
        // reach, and any two names that share an alias share it too. Spaces fold away in
        // skeleton, so "새로 고침" and "글꼴 크기" need no entry of their own. Font and size
        // stay apart: no one name matches both.
        ("공유", "share"), ("글꼴", "font"), ("폰트", "font"),
        ("글자크기", "size"), ("글꼴크기", "size"), ("fontsize", "size"),
        ("새로고침", "refresh"), ("reload", "refresh"),
    ].map { (skeleton($0.0), skeleton($0.1)) })

    /// Compatibility forms, case, marks, controls, format characters,
    /// separators and punctuation dropped; Hangul as its jamo.
    private static func skeleton(_ text: String) -> String {
        let folded = text.precomposedStringWithCompatibilityMapping.uppercased().lowercased()
            .decomposedStringWithCompatibilityMapping
        var view = String.UnicodeScalarView()
        for scalar in folded.unicodeScalars {
            switch scalar.properties.generalCategory {
            case .nonspacingMark, .spacingMark, .enclosingMark, .control, .format, .surrogate, .privateUse,
                 .unassigned, .spaceSeparator, .lineSeparator, .paragraphSeparator, .connectorPunctuation,
                 .dashPunctuation, .openPunctuation, .closePunctuation, .initialPunctuation,
                 .finalPunctuation, .otherPunctuation:
                continue
            default:
                view.append(scalar)
            }
        }
        return String(view)
    }

    /// One key for every label a single spoken name could match in
    /// live_screen, and coarser on purpose: it only ever takes elements out
    /// of an excerpt, so two names it confuses are refused, never mixed up.
    static func nameKey(_ label: String) -> String {
        var key = Array(skeleton(label).unicodeScalars)
        var stripped = true
        while stripped {
            stripped = false
            for suffix in nameSuffixes {
                let tail = Array(suffix.unicodeScalars)
                if key.count > tail.count, Array(key.suffix(tail.count)) == tail {
                    key.removeLast(tail.count); stripped = true; break
                }
            }
        }
        var view = String.UnicodeScalarView(); view.append(contentsOf: key)
        let text = String(view)
        return nameAliases[text] ?? text
    }
}

// MARK: - Haejo's own Live panel

/// No action of any Haejo task may put input into the menu app of a Live
/// build, whose approval panel it is, enforcing or not. Builds of the menu
/// app that carry a microphone purpose are Live builds; nothing else with
/// that bundle id has one. Reads stay allowed. Nothing is looked up unless
/// the target could name the menu app; then the validated process decides.
enum HaejoLiveOwnUI {
    static let menuBundle = "open330.haejo.app"
    /// The menu app's name, which `pid(forBundle:)` also resolves.
    static let menuName = "haejo"
    static let liveKey = "NSMicrophoneUsageDescription"

    enum Build: Equatable { case live, ordinary, unknown }

    /// The target text could resolve to the menu app: its bundle id or its
    /// name, in any case (as `pid(forBundle:)` compares them).
    static func mayName(_ target: String) -> Bool {
        let lowered = target.lowercased()
        return lowered == menuBundle || lowered == menuName
    }

    /// From the app's own Info.plist: unreadable or malformed is unknown,
    /// never "ordinary".
    static func build(info: [String: Any]?) -> Build {
        guard let info else { return .unknown }
        guard let raw = info[liveKey] else { return .ordinary }
        guard let text = raw as? String, !text.isEmpty else { return .unknown }
        return .live
    }

    /// A refusal, or nil to go on. `bundleOf` and `build` are asked about the
    /// validated target process only, and only when the target could name
    /// the menu app. An unreadable process or build refuses.
    static func refusal(name: String, target: String, pid: Int32,
                        bundleOf: (Int32) -> String?, build: (Int32) -> Build) -> [String: Any]? {
        guard name != "read", mayName(target) else { return nil }
        guard let bundle = bundleOf(pid) else { return HaejoLive.refusal("haejo_ui_input_refused") }
        guard bundle.lowercased() == menuBundle else { return nil }
        return build(pid) == .ordinary ? nil : HaejoLive.refusal("haejo_ui_input_refused")
    }
}

// MARK: - The connection

enum HaejoLiveAction: Equatable {
    case setAmount(index: Int, digits: String)
    case press(index: Int)
    /// The scroll area's index and the bar position (thousandths) to set.
    case scrollVertical(index: Int, to: Int)
    var index: Int {
        switch self { case .setAmount(let i, _), .press(let i), .scrollVertical(let i, _): return i }
    }
    var kind: HaejoLiveKind {
        switch self { case .setAmount: return .amount; case .press: return .submit; case .scrollVertical: return .scroll }
    }
    var name: String {
        switch self {
        case .setAmount: return "set_value"
        case .press: return "click"
        case .scrollVertical: return HaejoLiveScroll.actionName
        }
    }
}

struct HaejoLiveRequest: Equatable {
    var epoch: String
    var pid: Int32
    var target: String
    var binding: String?
    var action: HaejoLiveAction?
    /// A private scroll observation (`live_scroll: true`, observe only).
    var scroll = false
}

/// Epochs this process has bound. A live connection never reuses one, also
/// across the connections of a warm helper.
final class HaejoLiveEpochs: @unchecked Sendable {
    static let shared = HaejoLiveEpochs()
    static let capacity = 4096
    private let lock = NSLock()
    private var used = Set<String>()
    func claim(_ epoch: String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard used.count < Self.capacity, !used.contains(epoch) else { return false }
        used.insert(epoch); return true
    }
}

/// One connection's live state. Owned by the thread serving that connection.
final class HaejoLiveConnection {
    enum Admission: Equatable {
        case ordinary
        case live(HaejoLiveRequest)
        case refused(String)
    }
    private(set) var request: HaejoLiveRequest?
    private(set) var invalidated = false
    private(set) var actUsed = false
    /// The window and process instance the epoch was bound to. They stay
    /// pinned across `release_targets`.
    private(set) var windowID: Int?
    private(set) var processStart: Double?
    private var boundAt: Double?
    private var sawOrdinaryInput = false
    /// What is left of this directive's wait for a page (HaejoLiveWebContent).
    var pageWait = HaejoLiveWebContent.waitSeconds
    /// Set only by a live observation on this connection.
    var snapshot: HaejoLiveSnapshot?
    let epochs: HaejoLiveEpochs
    let clock: () -> Double
    let lifetime: Double

    init(epochs: HaejoLiveEpochs = .shared, clock: @escaping () -> Double = { ProcessInfo.processInfo.systemUptime },
         lifetime: Double = HaejoLive.directiveSeconds) {
        self.epochs = epochs; self.clock = clock; self.lifetime = lifetime
    }

    var bound: Bool { request != nil }
    var expired: Bool { boundAt.map { !(clock() - $0 < lifetime) } ?? false }
    /// The epoch this connection still serves; nil once ended or expired.
    var currentEpoch: String? { invalidated || expired ? nil : request?.epoch }

    /// Ends the directive on this connection: no live request is served again.
    func invalidate() { invalidated = true; snapshot = nil }

    /// The first live observation pins the process instance; later ones must match.
    func pin(start: Double) -> Bool {
        guard !invalidated, bound else { return false }
        if let processStart { return processStart == start }
        processStart = start; return true
    }

    /// Any malformed or out-of-contract live request ends the connection.
    private func fail(_ code: String) -> Admission { invalidate(); return .refused(code) }

    static func action(_ raw: Any?) -> HaejoLiveAction? {
        guard let action = raw as? [String: Any], let name = action["name"] as? String,
              let index = HaejoLive.wholeNumber(action["element_index"]), index >= 0, index < 100_000 else { return nil }
        switch name {
        case "set_value":
            guard Set(action.keys) == ["name", "element_index", "value"],
                  let digits = HaejoLive.positiveDigits(action["value"]) else { return nil }
            return .setAmount(index: index, digits: digits)
        case "click":
            guard Set(action.keys) == ["name", "element_index"] else { return nil }
            return .press(index: index)
        case HaejoLiveScroll.actionName:
            guard Set(action.keys) == ["name", "element_index", "to"],
                  let to = HaejoLive.wholeNumber(action["to"]), (0...HaejoLiveScroll.span).contains(to) else { return nil }
            return .scrollVertical(index: index, to: to)
        default:
            return nil
        }
    }

    /// Takes the live fields off `msg` and says how to serve it.
    func admit(_ msg: inout [String: Any]) -> Admission {
        let kind = msg["type"] as? String ?? ""
        let stray = msg.keys.contains {
            $0.hasPrefix("live") && !HaejoLive.fieldKeys.contains($0) && $0 != HaejoLiveScroll.flagKey
        }
        let rawEpoch = msg.removeValue(forKey: "live_epoch")
        let rawPID = msg.removeValue(forKey: "live_pid")
        let rawBinding = msg.removeValue(forKey: "live_binding")
        // The private scroll flag, taken off before any ordinary handling.
        let rawScroll = msg.removeValue(forKey: HaejoLiveScroll.flagKey)
        let carriesLive = rawEpoch != nil || rawPID != nil || rawBinding != nil
        if stray { return fail("live_field_invalid") }
        if invalidated { return .refused("live_connection_invalidated") }
        if bound && expired { return fail("live_session_expired") }
        // Only a launcher-bound live observe may carry it, as JSON true.
        if rawScroll != nil {
            guard carriesLive else { return fail("live_field_invalid") }
            guard kind == "observe", HaejoLiveScroll.flag(rawScroll) else { return fail("live_request_invalid") }
        }

        guard carriesLive else {
            if !bound {
                if ["observe", "act"].contains(kind) { sawOrdinaryInput = true }
                return .ordinary
            }
            // A bound connection is live to the end. Ping and the session's
            // own releases carry no live fields (the launcher adds them to
            // observe/act only). A release drops the leases and spends the
            // observation; the epoch, the pins and the act count stay.
            guard ["ping", "release_targets", "task_release"].contains(kind) else { return fail("live_downgrade_refused") }
            if kind == "release_targets" { snapshot = nil }
            return .ordinary
        }
        guard ["observe", "act"].contains(kind) else { return fail("live_request_not_allowed") }
        guard let epoch = HaejoLive.epoch(rawEpoch), let pid = HaejoLive.wholeNumber(rawPID),
              pid > 0, pid <= Int(Int32.max), let target = msg["target"] as? String, !target.isEmpty,
              let window = HaejoLive.wholeNumber(msg["window_scope_id"]), window > 0, window <= Int(UInt32.max)
        else { return fail("live_binding_incomplete") }
        let allowed = (kind == "observe" ? HaejoLive.observeKeys : HaejoLive.actKeys).union(HaejoLive.sessionKeys)
        guard Set(msg.keys).isSubset(of: allowed) else { return fail("live_request_invalid") }

        if let bound = request {
            guard bound.epoch == epoch else { return fail("live_epoch_stale") }
            guard bound.pid == Int32(pid), bound.target == target, windowID == window else { return fail("live_scope_changed") }
        } else {
            guard kind == "observe" else { return fail("live_requires_observation") }
            guard !sawOrdinaryInput else { return fail("live_mixed_connection") }
            guard epochs.claim(epoch) else { return fail("live_epoch_reused") }
            request = HaejoLiveRequest(epoch: epoch, pid: Int32(pid), target: target, binding: nil, action: nil)
            windowID = window; boundAt = clock()
        }
        var live = request!
        if kind == "observe" {
            guard rawBinding == nil else { return fail("live_request_invalid") }
            live.scroll = rawScroll != nil
            return .live(live)
        }
        // At most one act per directive, counted when it is asked for.
        guard !actUsed else { return fail("live_act_already_used") }
        actUsed = true
        guard let binding = HaejoLive.binding(rawBinding) else { return fail("live_binding_incomplete") }
        guard let action = Self.action(msg["action"]), msg["obs_id"] is String else { return fail("live_action_not_allowed") }
        if case .setAmount = action, msg["click_deadline_uptime"] != nil { return fail("live_request_invalid") }
        // A scroll act carries no deadline and no expectation of its own.
        if case .scrollVertical = action, msg["click_deadline_uptime"] != nil || msg["expect"] != nil {
            return fail("live_request_invalid")
        }
        live.binding = binding; live.action = action
        return .live(live)
    }
}

// MARK: - Carrying an admitted request to `handle`

/// An admitted live request, attached by `serve` to the message it passes
/// on, under `key`, only after `admit` refused any client-supplied `live*`
/// key. JSON cannot produce this type, so a client cannot forge it; it is
/// never serialized.
final class HaejoLiveContext {
    static let key = "live_context"
    let connection: HaejoLiveConnection
    let request: HaejoLiveRequest
    init(_ connection: HaejoLiveConnection, _ request: HaejoLiveRequest) {
        self.connection = connection; self.request = request
    }

    enum Route: Equatable { case ordinary, live, refused(String) }

    /// How `handle` serves `msg`. The in-flight record is the second lock: a
    /// live request whose marker went missing on the way is refused rather
    /// than served as an ordinary observe or act.
    static func route(_ msg: [String: Any], inFlight: HaejoLiveContext?) -> (Route, HaejoLiveContext?) {
        let kind = msg["type"] as? String ?? ""
        guard let raw = msg[key] else {
            if inFlight != nil { return (.refused("live_context_lost"), nil) }
            return (.ordinary, nil)
        }
        guard let context = raw as? HaejoLiveContext, let inFlight, context === inFlight,
              ["observe", "act"].contains(kind) else { return (.refused("live_context_invalid"), nil) }
        return (.live, context)
    }
}

/// The live request this process is serving right now, if any. Connections
/// are served one at a time per helper process (launcher mode: one; warm
/// mode: one owner under `modeWorker`), and this is locked regardless.
final class HaejoLiveInFlight: @unchecked Sendable {
    static let shared = HaejoLiveInFlight()
    private let lock = NSLock()
    private var value: HaejoLiveContext?
    var current: HaejoLiveContext? { lock.lock(); defer { lock.unlock() }; return value }
    /// Runs `body` with `context` in flight, and always clears it after.
    func serving<T>(_ context: HaejoLiveContext, _ body: () -> T) -> T {
        lock.lock(); value = context; lock.unlock()
        defer { lock.lock(); if value === context { value = nil }; lock.unlock() }
        return body()
    }
}

// MARK: - The page an element belongs to

/// The element's path to its application, read upward, judged without
/// guessing: a role or parent that could not be read makes it unknown, never
/// "native"; a path that does not pass through the pinned window, or that
/// does not end at the application, is unknown; more than one web area on it
/// is a nested frame.
enum HaejoLiveAncestry {
    static let maxDepth = 64
    enum Step: Equatable {
        case node(role: String?, scopedWindow: Bool)
        /// The last node had no parent; true when it is the AXApplication.
        case end(appRoot: Bool)
        case failed
    }
    enum Result: Equatable { case native, web(area: Int, topLevel: Bool), unknown }

    static func evaluate(_ steps: [Step]) -> Result {
        var areas: [Int] = [], window = false, ended = false
        for (position, step) in steps.enumerated() {
            switch step {
            case .node(let role, let scopedWindow):
                guard !ended, let role else { return .unknown }
                if role == "AXWebArea" {
                    // A web area above the window is not this window's page.
                    if window { return .unknown }
                    areas.append(position)
                }
                if scopedWindow {
                    guard role == "AXWindow", !window else { return .unknown }
                    window = true
                }
            case .end(let appRoot):
                guard appRoot, window, position == steps.count - 1 else { return .unknown }
                ended = true
            case .failed:
                return .unknown
            }
        }
        guard ended else { return .unknown }
        guard let first = areas.first else { return .native }
        return .web(area: first, topLevel: areas.count == 1)
    }

    enum Up<Node> { case parent(Node), top, failed }

    /// The reads `context` makes, each given the seconds it may take. Only
    /// reads: nothing here sets, focuses or acts.
    struct Reader<Node> {
        /// This node's role and parent, in one bounded step.
        var step: (Node, Float) -> (role: String?, up: Up<Node>)
        var isWindow: (Node) -> Bool
        /// Same node (a parent that leads back is a cycle, never a path).
        var same: (Node, Node) -> Bool
        /// A web area's identity for the binding.
        var identity: (Node) -> Int
        var page: (Node, Float) -> String?
        var frame: (Node, Float) -> CGRect?
    }

    /// One read's budget: what is left before `deadline`, at most the
    /// per-read timeout; nil when nothing is left (or the clock is unusable).
    static func budget(now: Double, deadline: Double) -> Float? {
        let left = deadline - now
        guard left.isFinite, left > 0 else { return nil }
        return Float(min(left, Double(HaejoLiveReader.messagingTimeout)))
    }

    /// The path upward from `start`. Every read starts before `deadline` with
    /// at most the time left, and must also end by it; a stop, a late or
    /// failed read, a cycle or too long a path ends it with `.failed`, which
    /// `evaluate` judges unknown. Nothing is read twice or retried.
    static func read<Node>(from start: Node, reader: Reader<Node>, now: () -> Double, deadline: Double,
                           stopped: () -> Bool) -> (steps: [Step], nodes: [Node]) {
        var steps: [Step] = [], nodes: [Node] = []
        var node: Node? = start
        while let current = node {
            guard !stopped(), let timeout = budget(now: now(), deadline: deadline),
                  nodes.count < maxDepth, !nodes.contains(where: { reader.same($0, current) })
            else { steps.append(.failed); break }
            let (role, up) = reader.step(current, timeout)
            steps.append(.node(role: role, scopedWindow: reader.isWindow(current)))
            nodes.append(current)
            guard now() <= deadline else { steps.append(.failed); break }
            switch up {
            case .parent(let parent): node = parent
            case .top: steps.append(.end(appRoot: role == "AXApplication")); node = nil
            case .failed: steps.append(.failed); node = nil
            }
        }
        return (steps, nodes)
    }

    /// The page an element sits on, from its whole path to the application
    /// through the pinned window: native, one top-level web area with its
    /// address and visible area as read, a nested frame, or unknown. A read
    /// that fails, is late or is cut short by a stop is unknown, never
    /// "native" and never "visible".
    static func context<Node>(_ facts: inout HaejoLiveFacts, from start: Node, reader: Reader<Node>,
                              now: () -> Double, deadline: Double, stopped: () -> Bool) {
        let path = read(from: start, reader: reader, now: now, deadline: deadline, stopped: stopped)
        func inTime() -> Bool { !stopped() && now() <= deadline }
        switch evaluate(path.steps) {
        case .native:
            facts.web = false; facts.webTopLevel = false; facts.webArea = 0; facts.page = nil
            facts.viewport = clip(path, reader: reader, now: now, deadline: deadline, stopped: stopped)
            facts.nativeViewport = facts.viewport != .none
        case .unknown:
            facts.ancestryUnknown = true
        case .web(let position, let topLevel):
            let area = path.nodes[position]
            facts.web = true
            facts.webTopLevel = topLevel
            facts.webArea = reader.identity(area)
            guard !stopped(), let timeout = budget(now: now(), deadline: deadline) else { facts.ancestryUnknown = true; return }
            facts.page = reader.page(area, timeout)
            guard inTime() else { facts.ancestryUnknown = true; return }
            // A nested frame is refused on its page evidence: no frame read.
            facts.viewport = .none; facts.nativeViewport = false
            guard topLevel else { return }
            facts.viewport = clip(path, reader: reader, now: now, deadline: deadline, stopped: stopped)
        }
    }

    /// Every scroll area strictly between the element and the pinned window
    /// on the path already read (inside the page, around it or native, direct
    /// or not), their frames intersected. Only those nodes' frames are read,
    /// nothing else. `.none` when the path has no scroll area. Each read
    /// starts with budget and must end by `deadline` with no stop; one that
    /// is late, stopped, unreadable or not a usable rectangle, or an
    /// intersection with no usable area, is `.unknown` and ends the reads.
    static func clip<Node>(_ path: (steps: [Step], nodes: [Node]), reader: Reader<Node>, now: () -> Double,
                           deadline: Double, stopped: () -> Bool) -> HaejoLiveViewport {
        guard let window = path.steps.firstIndex(where: {
            if case .node(_, scopedWindow: true) = $0 { return true } else { return false }
        }), window < path.nodes.count else { return .unknown }
        var area: CGRect? = nil
        for position in 1..<max(window, 1) where path.steps[position] == .node(role: "AXScrollArea", scopedWindow: false) {
            guard !stopped(), let timeout = budget(now: now(), deadline: deadline) else { return .unknown }
            let frame = reader.frame(path.nodes[position], timeout)
            guard !stopped(), now() <= deadline, let frame, HaejoLive.wireRect(frame) != nil else { return .unknown }
            let shared = area.map { $0.intersection(frame) } ?? frame
            guard !shared.isNull, HaejoLive.wireRect(shared) != nil else { return .unknown }
            area = shared
        }
        return area.map { .known($0) } ?? .none
    }
}

/// Reads kept for one pass, so controls that share a path read it once.
/// Only reads that answered are kept: a failed or unreadable one is asked
/// again (within its own budget) by whoever needs it next.
final class HaejoLiveMemo<Node, Value> {
    private var buckets: [Int: [(node: Node, value: Value)]] = [:]
    private let key: (Node) -> Int
    private let same: (Node, Node) -> Bool
    init(key: @escaping (Node) -> Int, same: @escaping (Node, Node) -> Bool) { self.key = key; self.same = same }
    func value(_ node: Node) -> Value? { buckets[key(node)]?.first { same($0.node, node) }?.value }
    func keep(_ node: Node, _ value: Value) { buckets[key(node), default: []].append((node, value)) }
}

extension HaejoLiveAncestry.Reader {
    /// The same reads, each node's role and parent, and each frame, read at
    /// most once while it answers. `identity` only spreads the nodes over
    /// buckets; `same` decides.
    func memoized() -> HaejoLiveAncestry.Reader<Node> {
        let steps = HaejoLiveMemo<Node, (role: String?, up: HaejoLiveAncestry.Up<Node>)>(key: identity, same: same)
        let frames = HaejoLiveMemo<Node, CGRect>(key: identity, same: same)
        let step = self.step, frame = self.frame
        var copy = self
        copy.step = { node, timeout in
            if let kept = steps.value(node) { return kept }
            let read = step(node, timeout)
            var answered = read.role != nil
            if case .failed = read.up { answered = false }
            if answered { steps.keep(node, read) }
            return read
        }
        copy.frame = { node, timeout in
            if let kept = frames.value(node) { return kept }
            let read = frame(node, timeout)
            if let read { frames.keep(node, read) }
            return read
        }
        return copy
    }
}

// MARK: - What is on top of an element

/// Whether what the app shows at a point is the element (or part of it).
/// The question goes to the target app's own element, never the
/// system-wide one: other apps' windows, Haejo's panel and its ring are
/// the overlay's to judge, and are no part of this answer.
enum HaejoLiveHit {
    /// `.covered`: something else of the app (or another process) answered
    /// at a point. `.unknown`: a point could not be asked or the answer not
    /// followed in time. Only `.shown` lets anything through.
    enum Verdict: Equatable { case shown, covered, unknown }

    /// The part of `frame` that can show: inside the window and inside the
    /// known scroll area, at least `minimumSide` on each side. nil when it
    /// is not, when the scroll area is unknown, or a rectangle is unusable.
    static func area(_ frame: CGRect?, window: CGRect, viewport: HaejoLiveViewport) -> CGRect? {
        guard let frame, HaejoLive.wireRect(frame) != nil, HaejoLive.wireRect(window) != nil else { return nil }
        var shown = frame.intersection(window)
        switch viewport {
        case .none: break
        case .unknown: return nil
        case .known(let viewport):
            guard HaejoLive.wireRect(viewport) != nil else { return nil }
            shown = shown.intersection(viewport)
        }
        guard !shown.isNull, HaejoLive.validFrame(shown), shown.width >= HaejoLiveBinding.minimumSide,
              shown.height >= HaejoLiveBinding.minimumSide else { return nil }
        return shown
    }

    /// How far an edge middle sits inside its edge, in points. A cover
    /// thinner than this along an edge is not seen.
    static let edgeInset: CGFloat = 1.1
    /// How far a corner sample sits inside both of its edges, in points. A
    /// cover smaller than this in a corner is not seen. A corner rounded with
    /// a radius above about 7.7 points (2.25 / (1 - 1/√2)) leaves this point
    /// outside the control: the page or a parent answers there, the verdict
    /// is `.covered` and the control is refused, never wrongly passed.
    static let cornerInset: CGFloat = 2.25
    /// How many points a `full` check asks of an element that can show.
    static let fullPoints = 9

    /// `wanted` points inside an edge, never past a quarter of the side, so
    /// even a `minimumSide` element keeps nine distinct points inside it.
    static func inset(_ wanted: CGFloat, side: CGFloat) -> CGFloat { min(wanted, side / 4) }

    /// Points to ask, in global top-left screen points: the centre of the
    /// part that can show and, when `full`, the middle of each edge moved
    /// `edgeInset` inward (top, right, bottom, left), then each corner moved
    /// `cornerInset` inward on both axes (top left, top right, bottom right,
    /// bottom left): `fullPoints` in all. Empty when nothing of the element
    /// can show.
    static func points(_ frame: CGRect?, window: CGRect, viewport: HaejoLiveViewport, full: Bool) -> [CGPoint] {
        guard let shown = area(frame, window: window, viewport: viewport) else { return [] }
        let centre = CGPoint(x: shown.midX, y: shown.midY)
        guard full else { return [centre] }
        let ex = inset(edgeInset, side: shown.width), ey = inset(edgeInset, side: shown.height)
        let cx = inset(cornerInset, side: shown.width), cy = inset(cornerInset, side: shown.height)
        return [centre,
                CGPoint(x: shown.midX, y: shown.minY + ey), CGPoint(x: shown.maxX - ex, y: shown.midY),
                CGPoint(x: shown.midX, y: shown.maxY - ey), CGPoint(x: shown.minX + ex, y: shown.midY),
                CGPoint(x: shown.minX + cx, y: shown.minY + cy), CGPoint(x: shown.maxX - cx, y: shown.minY + cy),
                CGPoint(x: shown.maxX - cx, y: shown.maxY - cy), CGPoint(x: shown.minX + cx, y: shown.maxY - cy)]
    }

    /// An editable candidate showing wider than this gets two more points.
    static let wideSide: CGFloat = 160

    /// The points a candidate must show at, when observed and again before an
    /// input: all `fullPoints` and, for a settable text field showing wider
    /// than `wideSide`, the centreline at 25% and 75% of its width, last.
    /// Same judge, same deadline: a point not reached in time is `.unknown`.
    static func candidatePoints(_ facts: HaejoLiveFacts, window: CGRect) -> [CGPoint] {
        let base = points(facts.frame, window: window, viewport: facts.viewport, full: true)
        guard base.count == fullPoints, facts.candidate, facts.role == "AXTextField", facts.valueSettable,
              let shown = area(facts.frame, window: window, viewport: facts.viewport),
              shown.width > wideSide else { return base }
        return base + [CGPoint(x: shown.minX + shown.width * 0.25, y: shown.midY),
                       CGPoint(x: shown.minX + shown.width * 0.75, y: shown.midY)]
    }

    /// Corner inset for the read-only web dialog proof only
    /// (`HaejoLiveOcclusion.proveWebDialogs`): a web button's rounded corner
    /// (about 8 points of radius) leaves a `cornerInset` sample outside it.
    /// Still clamped by `inset`; every other check keeps `cornerInset`.
    static let webDialogCornerInset: CGFloat = 3.5

    /// `points(full: true)` with `webDialogCornerInset` corners: the same
    /// centre and edge middles, the same order, `fullPoints` in all; empty
    /// when nothing can show. Read-only proof points; never an input check.
    static func webDialogPoints(_ frame: CGRect?, window: CGRect, viewport: HaejoLiveViewport) -> [CGPoint] {
        guard let shown = area(frame, window: window, viewport: viewport) else { return [] }
        let ex = inset(edgeInset, side: shown.width), ey = inset(edgeInset, side: shown.height)
        let cx = inset(webDialogCornerInset, side: shown.width), cy = inset(webDialogCornerInset, side: shown.height)
        return [CGPoint(x: shown.midX, y: shown.midY),
                CGPoint(x: shown.midX, y: shown.minY + ey), CGPoint(x: shown.maxX - ex, y: shown.midY),
                CGPoint(x: shown.midX, y: shown.maxY - ey), CGPoint(x: shown.minX + ex, y: shown.midY),
                CGPoint(x: shown.minX + cx, y: shown.minY + cy), CGPoint(x: shown.maxX - cx, y: shown.minY + cy),
                CGPoint(x: shown.maxX - cx, y: shown.maxY - cy), CGPoint(x: shown.minX + cx, y: shown.maxY - cy)]
    }

    /// The reads `judge` makes. Only reads: nothing here sets, focuses or acts.
    struct Probe<Node> {
        /// The app's own element at a point (AXUIElementCopyElementAtPosition
        /// on the application element), within the seconds given; nil when
        /// nothing answered.
        var hit: (CGPoint, Float) -> Node?
        /// The process an element belongs to; nil when unreadable.
        var owner: (Node) -> Int32?
        /// Parents, sameness and the pinned window (`isWindow`).
        var reader: HaejoLiveAncestry.Reader<Node>
        /// A node's AXSubrole within the seconds given; nil when unreadable.
        /// Asked only of AXGroup nodes on the path of a name collision
        /// (`HaejoLiveOcclusion.proveWebDialogs`). nil (the default): no
        /// dialog is ever proven and the collision stays withheld.
        var subrole: ((Node, Float) -> String?)? = nil
    }

    /// Every point, in order, must answer with `target` itself or something
    /// inside it, found by following parents upward from the answer. The
    /// first point that does not decides: another process, another window
    /// of the app or reaching the pinned window or the application first is
    /// `.covered` (an overlay, a sibling, a clipping container or a parent of
    /// the target answered). No answer, an unreadable owner or parent, a
    /// cycle, a path past `maxDepth`, a stop or no time left is `.unknown`.
    /// Each read starts with budget and must end by `deadline`.
    static func judge<Node>(_ target: Node, at points: [CGPoint], pid: Int32, probe: Probe<Node>,
                            now: () -> Double, deadline: Double, stopped: () -> Bool) -> Verdict {
        guard pid > 0, !points.isEmpty else { return .unknown }
        for point in points {
            guard point.x.isFinite, point.y.isFinite, !stopped(),
                  let timeout = HaejoLiveAncestry.budget(now: now(), deadline: deadline) else { return .unknown }
            let found = probe.hit(point, timeout)
            guard !stopped(), now() <= deadline, let found else { return .unknown }
            guard let owner = probe.owner(found) else { return .unknown }
            guard owner == pid else { return .covered }
            let verdict = within(found, target, reader: probe.reader, now: now, deadline: deadline, stopped: stopped)
            guard verdict == .shown else { return verdict }
        }
        return .shown
    }

    /// `found` is `target` or lies inside it.
    static func within<Node>(_ found: Node, _ target: Node, reader: HaejoLiveAncestry.Reader<Node>,
                             now: () -> Double, deadline: Double, stopped: () -> Bool) -> Verdict {
        var node = found
        var seen: [Node] = []
        while true {
            if reader.same(node, target) { return .shown }
            if reader.isWindow(node) { return .covered }
            guard seen.count < HaejoLiveAncestry.maxDepth, !seen.contains(where: { reader.same($0, node) }) else {
                return .unknown
            }
            seen.append(node)
            guard !stopped(), let timeout = HaejoLiveAncestry.budget(now: now(), deadline: deadline) else { return .unknown }
            let (role, up) = reader.step(node, timeout)
            guard !stopped(), now() <= deadline else { return .unknown }
            switch up {
            case .parent(let parent):
                // Another window of the app (the pinned one returned above).
                if role == "AXWindow" { return .covered }
                node = parent
            case .top: return role == "AXApplication" ? .covered : .unknown
            case .failed: return .unknown
            }
        }
    }
}

/// The hit checks of one live observation and of the recheck before an
/// input, apart from AX so they can be run on made-up elements.
enum HaejoLiveOcclusion {
    /// The ordinary controls' checks run after every candidate's, at most
    /// this long, and end this long before the observation's deadline so its
    /// last reads (front, window, pointer) still fit.
    static let lookupSeconds: Double = 0.5
    static let reserveSeconds: Double = 0.2

    /// Candidates first, every `candidatePoints` point each: every candidate gets
    /// a verdict, `.unknown` when it was past the candidate budget, its page
    /// unknown, not visible by geometry or out of time. Then, while time is
    /// left, each listable ordinary control in observation order: its path
    /// (shared reads kept once), every scroll area on it, and its centre.
    /// `.covered` only on reads that all answered: something else is on top,
    /// or the known scroll areas leave nothing of it. A path, scroll area or
    /// point that could not be read is `.unknown`, and so is every listable
    /// control the time, a stop or an unusable clock left unexamined (its
    /// half-read facts dropped): none leaves here without a verdict.
    static func observe<Node>(_ elements: inout [(index: Int, facts: HaejoLiveFacts)], node: (Int) -> Node,
                              window: CGRect, pid: Int32, probe: HaejoLiveHit.Probe<Node>,
                              now: () -> Double, deadline: Double, stopped: () -> Bool) {
        defer { markUnexamined(&elements, window: window) }
        // Only `proveWebDialogs` below may say so, on its own reads.
        for i in elements.indices where elements[i].facts.webDialog { elements[i].facts.webDialog = false }
        var candidates = 0
        for i in elements.indices where elements[i].facts.candidate {
            candidates += 1
            // Only the overflow pass below may say so, on its own reads.
            elements[i].facts.recallShown = false
            let facts = elements[i].facts
            if candidates > HaejoLive.maxCandidates || facts.ancestryUnknown
                || !HaejoLiveBinding.visible(facts, window) {
                elements[i].facts.hit = .unknown
                continue
            }
            let points = HaejoLiveHit.candidatePoints(facts, window: window)
            elements[i].facts.hit = HaejoLiveHit.judge(node(elements[i].index), at: points, pid: pid, probe: probe,
                                                       now: now, deadline: deadline, stopped: stopped)
        }
        let start = now()
        guard start.isFinite, deadline.isFinite else { return }
        let end = min(deadline - reserveSeconds, start + lookupSeconds)
        func inTime() -> Bool { !stopped() && now() <= end }
        recallOverflow(&elements, node: node, window: window, pid: pid, probe: probe, now: now, end: end,
                       stopped: stopped)
        for i in elements.indices where !elements[i].facts.candidate
            && HaejoLiveSnapshotBuilder.listable(elements[i].facts, window) {
            guard !stopped(), HaejoLiveAncestry.budget(now: now(), deadline: end) != nil else { return }
            var facts = elements[i].facts
            let target = node(elements[i].index)
            let path = HaejoLiveAncestry.read(from: target, reader: probe.reader, now: now, deadline: end, stopped: stopped)
            guard inTime() else { return }
            if HaejoLiveAncestry.evaluate(path.steps) == .unknown {
                facts.ancestryUnknown = true
                facts.hit = .unknown
            } else {
                let viewport = HaejoLiveAncestry.clip(path, reader: probe.reader, now: now, deadline: end, stopped: stopped)
                guard inTime() else { return }
                facts.viewport = viewport
                let points = HaejoLiveHit.points(facts.frame, window: window, viewport: viewport, full: false)
                if viewport == .unknown {
                    facts.hit = .unknown
                } else if points.isEmpty {
                    facts.hit = .covered
                } else {
                    let verdict = HaejoLiveHit.judge(target, at: points, pid: pid, probe: probe, now: now, deadline: end,
                                                     stopped: stopped)
                    guard inTime() else { return }
                    facts.hit = verdict
                }
            }
            elements[i].facts = facts
        }
        proveWebDialogs(&elements, node: node, window: window, pid: pid, probe: probe, now: now, end: end,
                        stopped: stopped)
    }

    /// For each name collision `HaejoLiveSnapshotBuilder.dialogCollisions`
    /// finds (none, no reads), inside the ordinary controls' window (`end`):
    /// the shown button's path again (shared reads kept once), which must be
    /// one top-level web area through the pinned window; every scroll area on
    /// it, which must give the viewport already judged; the AXSubrole of the
    /// AXGroup nodes between the button and that web area only, until one is
    /// AXApplicationDialog; then all `fullPoints` points (corners at
    /// `HaejoLiveHit.webDialogCornerInset`), every one showing
    /// the button. Only then `webDialog`. A native or nested path, no
    /// `probe.subrole`, an unreadable subrole, a stop or no time left: nothing.
    static func proveWebDialogs<Node>(_ elements: inout [(index: Int, facts: HaejoLiveFacts)], node: (Int) -> Node,
                                      window: CGRect, pid: Int32, probe: HaejoLiveHit.Probe<Node>,
                                      now: () -> Double, end: Double, stopped: () -> Bool) {
        guard let subrole = probe.subrole else { return }
        func inTime() -> Bool { !stopped() && now() <= end }
        for i in HaejoLiveSnapshotBuilder.dialogCollisions(elements, window: window) {
            guard !stopped(), HaejoLiveAncestry.budget(now: now(), deadline: end) != nil else { return }
            let facts = elements[i].facts
            let target = node(elements[i].index)
            let path = HaejoLiveAncestry.read(from: target, reader: probe.reader, now: now, deadline: end, stopped: stopped)
            guard inTime() else { return }
            guard case .web(let area, topLevel: true) = HaejoLiveAncestry.evaluate(path.steps),
                  area > 1, area < path.nodes.count, area < path.steps.count else { continue }
            let viewport = HaejoLiveAncestry.clip(path, reader: probe.reader, now: now, deadline: end, stopped: stopped)
            guard inTime() else { return }
            guard viewport != .unknown, viewport == facts.viewport, HaejoLiveBinding.visible(facts, window) else { continue }
            var dialog = false
            for position in 1..<area where path.steps[position] == .node(role: "AXGroup", scopedWindow: false) {
                guard !stopped(), let timeout = HaejoLiveAncestry.budget(now: now(), deadline: end) else { return }
                let read = subrole(path.nodes[position], timeout)
                guard inTime() else { return }
                if read == "AXApplicationDialog" { dialog = true; break }
            }
            guard dialog else { continue }
            // All nine points at the web dialog corner inset; one judge, no
            // retry or fallback on a point that does not show the button.
            let points = HaejoLiveHit.webDialogPoints(facts.frame, window: window, viewport: viewport)
            guard points.count == HaejoLiveHit.fullPoints else { continue }
            let verdict = HaejoLiveHit.judge(target, at: points, pid: pid, probe: probe, now: now, deadline: end,
                                             stopped: stopped)
            guard inTime() else { return }
            guard verdict == .shown else { continue }
            elements[i].facts.webDialog = true
        }
    }

    /// Candidates past the detail budget (ranks `maxCandidates + 1` up to
    /// `maxCandidates + recallCandidates`), in observation order, inside the
    /// ordinary controls' window (`end`): no value, page, settable, action or
    /// focus read, only the path (shared reads kept once), every scroll area
    /// on it and all `fullPoints` points. One that is listable and named, on a read
    /// native or top-level web path, wholly visible in the window and every
    /// scroll area, with every point showing it, gets `.shown` and
    /// `recallShown`. Anything else, or anything not reached in time, past
    /// the cap or after a stop, keeps `.unknown`: withheld, its name hidden.
    static func recallOverflow<Node>(_ elements: inout [(index: Int, facts: HaejoLiveFacts)], node: (Int) -> Node,
                                     window: CGRect, pid: Int32, probe: HaejoLiveHit.Probe<Node>,
                                     now: () -> Double, end: Double, stopped: () -> Bool) {
        func inTime() -> Bool { !stopped() && now() <= end }
        var rank = 0
        for i in elements.indices where elements[i].facts.candidate {
            rank += 1
            guard rank > HaejoLive.maxCandidates else { continue }
            guard rank <= HaejoLive.maxCandidates + recallCandidates, !stopped(),
                  HaejoLiveAncestry.budget(now: now(), deadline: end) != nil else { return }
            var facts = elements[i].facts
            guard HaejoLiveSnapshotBuilder.listable(facts, window), !facts.label.isEmpty else { continue }
            let target = node(elements[i].index)
            let path = HaejoLiveAncestry.read(from: target, reader: probe.reader, now: now, deadline: end, stopped: stopped)
            guard inTime() else { return }
            switch HaejoLiveAncestry.evaluate(path.steps) {
            case .native, .web(_, topLevel: true): break
            default: continue
            }
            let viewport = HaejoLiveAncestry.clip(path, reader: probe.reader, now: now, deadline: end, stopped: stopped)
            guard inTime() else { return }
            facts.viewport = viewport
            guard viewport != .unknown, HaejoLiveBinding.visible(facts, window) else { continue }
            let points = HaejoLiveHit.points(facts.frame, window: window, viewport: viewport, full: true)
            guard points.count == HaejoLiveHit.fullPoints else { continue }
            let verdict = HaejoLiveHit.judge(target, at: points, pid: pid, probe: probe, now: now, deadline: end,
                                             stopped: stopped)
            guard inTime() else { return }
            guard verdict == .shown else { continue }
            facts.hit = .shown
            facts.recallShown = true
            elements[i].facts = facts
        }
    }

    /// At most this many candidates past the detail budget are looked at
    /// for a read-only listing.
    static let recallCandidates = 16

    /// Every listable ordinary control still without a verdict: `.unknown`.
    /// Its facts stay as first read; nothing half-read is kept.
    static func markUnexamined(_ elements: inout [(index: Int, facts: HaejoLiveFacts)], window: CGRect) {
        for i in elements.indices where !elements[i].facts.candidate && elements[i].facts.hit == nil
            && HaejoLiveSnapshotBuilder.listable(elements[i].facts, window) {
            elements[i].facts.hit = .unknown
        }
    }

    /// Fresh facts of a bound element (or its pair) with every `candidatePoints`
    /// point asked again; nil unless every one shows the element, it is visible
    /// by geometry in `window` and the reads ended in time without a stop.
    static func confirm<Node>(_ facts: HaejoLiveFacts?, node: Node, window: CGRect, pid: Int32,
                              probe: HaejoLiveHit.Probe<Node>, now: () -> Double, deadline: Double,
                              stopped: () -> Bool) -> HaejoLiveFacts? {
        guard var facts, !facts.ancestryUnknown, HaejoLiveBinding.visible(facts, window) else { return nil }
        let points = HaejoLiveHit.candidatePoints(facts, window: window)
        facts.hit = HaejoLiveHit.judge(node, at: points, pid: pid, probe: probe, now: now, deadline: deadline, stopped: stopped)
        guard facts.hit == .shown, !stopped(), now() <= deadline else { return nil }
        return facts
    }

    /// The recheck's binding from facts just read: the element, then (for a
    /// submit) its paired amount field, each confirmed on top, and only then
    /// hashed. nil binds nothing (`live_target_changed`, or the stop).
    static func binding<Node>(epoch: String, scope: HaejoLiveScope, index: Int, node: Node, facts: HaejoLiveFacts,
                              pair: (index: Int, node: Node, facts: HaejoLiveFacts)?, probe: HaejoLiveHit.Probe<Node>,
                              now: () -> Double, deadline: Double, stopped: () -> Bool) -> String? {
        guard let mine = confirm(facts, node: node, window: scope.windowFrame, pid: scope.pid, probe: probe,
                                 now: now, deadline: deadline, stopped: stopped) else { return nil }
        guard let pair else { return HaejoLiveBinding.amount(epoch: epoch, scope: scope, index: index, facts: mine) }
        guard let theirs = confirm(pair.facts, node: pair.node, window: scope.windowFrame, pid: scope.pid, probe: probe,
                                   now: now, deadline: deadline, stopped: stopped) else { return nil }
        return HaejoLiveBinding.submit(epoch: epoch, scope: scope, index: index, facts: mine,
                                       pairedIndex: pair.index, paired: theirs)
    }
}

// MARK: - The recheck before each input

/// What must still hold immediately before the one input. The standing
/// conditions (stop, caller, deadline, epoch) are checked before the reads
/// and again after them, so a stop that lands during a slow AX read wins.
struct HaejoLiveGuard {
    var stopped: () -> Bool
    var callerGone: () -> Bool
    var expired: () -> Bool = { false }
    /// The request's input deadline has passed (`inputDeadlinePassed(now:request:click:)`).
    var inputDeadlinePassed: () -> Bool = { false }
    var currentEpoch: () -> String?
    var observationCurrent: () -> Bool
    var scopeCurrent: () -> Bool
    /// Read now: the pinned app is in front with its pinned window in front.
    var foreground: () -> Bool = { false }
    var freshBinding: () -> String?

    /// The cheap standing conditions only (no AX read): stop, caller,
    /// expiry, the act's input deadline, epoch. Asked again directly before
    /// the caret, at every turn of the focus wait, and before the write or press.
    func standing(epoch: String) -> String? {
        if stopped() { return "aborted_by_user" }
        if callerGone() { return "client_disconnected" }
        if expired() { return "live_session_expired" }
        if inputDeadlinePassed() { return "input_deadline_expired" }
        guard currentEpoch() == epoch else { return "live_epoch_stale" }
        return nil
    }

    /// The request's own deadline when the session set one: the earlier of
    /// the caller's `click_deadline_uptime` and the lease cap, moved only by
    /// a menu card's actual wait (as `act` moves the ordinary input deadline).
    /// Without it, the caller's raw deadline; with neither, none.
    static func inputDeadlinePassed(now: Double, request: Double?, click: Double?) -> Bool {
        guard let deadline = request ?? click else { return false }
        return !(now < deadline)
    }

    func problem(epoch: String, binding: String) -> String? {
        func standing() -> String? { self.standing(epoch: epoch) }
        if let problem = standing() { return problem }
        guard observationCurrent() else { return "live_observation_stale" }
        guard scopeCurrent() else { return "window_scope_changed" }
        guard foreground() else { return "live_foreground_changed" }
        // A read cut short by a stop reports the stop, not a changed target.
        guard let fresh = freshBinding(), !binding.isEmpty, fresh == binding else { return standing() ?? "live_target_changed" }
        // After the slow reads: everything that can change without the
        // element changing, read again, the front last.
        if let problem = standing() { return problem }
        guard scopeCurrent() else { return "window_scope_changed" }
        guard foreground() else { return "live_foreground_changed" }
        // A stop that landed during those last reads still wins.
        return standing()
    }

    /// The pinned window as read now, within what is left before
    /// `deadline`: nil when it is unreadable, late, cut short by a stop, not
    /// a frame the wire accepts, or not where the observation saw it (after
    /// rounding). Only a read; the caller judges eligibility with it.
    static func window<Node>(_ window: Node, read: (Node, Float) -> CGRect?, observed: CGRect,
                             now: () -> Double, deadline: Double, stopped: () -> Bool) -> CGRect? {
        guard !stopped(), let timeout = HaejoLiveAncestry.budget(now: now(), deadline: deadline) else { return nil }
        let frame = read(window, timeout)
        guard !stopped(), now() <= deadline, let frame, let fresh = HaejoLive.wireRect(frame),
              let seen = HaejoLive.wireRect(observed), fresh == seen else { return nil }
        return frame
    }
}

// MARK: - The one dispatch

/// Everything the dispatch touches, so it can be exercised without a screen.
struct HaejoLiveIO {
    /// nil while the directive is still safe; otherwise a static reason.
    var recheck: () -> String?
    /// The cheap standing conditions (`HaejoLiveGuard.standing`), asked
    /// directly before the quiet focus, the write and the press, after every
    /// slower read. No AX read.
    var halted: () -> String? = { nil }
    /// A page field takes AXValue only while it holds DOM focus.
    var needsFocus: Bool = false
    var isFocused: () -> Bool = { true }
    /// Quiet focus (no activation); true once the element reports focus.
    var focusQuietly: () -> Bool = { false }
    /// The app's focused element is exactly this element.
    var focusIsExact: () -> Bool = { false }
    /// The target app came to the front during this dispatch.
    var activated: () -> Bool = { false }
    var write: (String) -> AXError
    var read: () -> String?
    var press: () -> AXError
    var settle: (Double, () -> Bool) -> Bool = HaejoLiveIO.bounded

    static func bounded(_ seconds: Double, _ done: () -> Bool) -> Bool {
        let end = ProcessInfo.processInfo.systemUptime + seconds
        repeat {
            if done() { return true }
            Thread.sleep(forTimeInterval: 0.05)
        } while ProcessInfo.processInfo.systemUptime < end
        return done()
    }
}

/// The quiet focus before a page field's write, apart from the dispatch: one
/// caret, then a bounded wait that only reads. It never writes, presses or
/// places the caret again.
enum HaejoLiveFocus {
    /// The caret placed once at `length` (the bound value's length, which the
    /// recheck just hashed again; no read of its own), then DOM focus awaited
    /// at most `wait` seconds by read-only polls. A halt (stop, caller exit,
    /// expiry, input deadline) directly before the caret, at any turn of the
    /// wait or during the read that saw the focus ends it at once with false;
    /// the caller then reports the halt.
    static func quietly(length: Int, halted: () -> String?, place: (Int) -> Bool, focused: () -> Bool,
                        now: () -> Double, wait: Double, pause: () -> Void) -> Bool {
        guard length >= 0, halted() == nil, place(length) else { return false }
        let end = now() + wait
        while true {
            guard halted() == nil else { return false }
            // A halt during the read that saw the focus still ends it here.
            if focused() { return halted() == nil }
            guard now() < end else { return false }
            pause()
        }
    }
}

enum HaejoLiveDispatch {
    static func reply(_ action: HaejoLiveAction, epoch: String, obsID: String, outcome: String,
                      error: String? = nil, effect: String? = nil) -> [String: Any] {
        let kind: String
        switch action.kind { case .amount: kind = "set_amount"; case .submit: kind = "submit"; case .scroll: kind = "scroll" }
        let live: [String: Any] = ["epoch": epoch, "outcome": outcome, "kind": kind]
        if let error {
            return ["type": "error", "error": error, "effect": effect ?? "not_started", "live": live]
        }
        return ["type": "acted", "action": action.name, "obs_id": obsID, "live": live,
                "unverified": outcome != "verified"]
    }

    /// Whether the bound element needs strict DOM focus before its write,
    /// from the page evidence the binding was made on (and that the recheck
    /// hashes again): any sign of web content counts, never a fresh walk.
    static func needsFocus(_ item: HaejoLiveItem) -> Bool {
        item.kind == .amount && (item.facts.web || item.facts.webArea != 0 || item.facts.page != nil)
    }

    /// Exactly one AX write or AXPress, never retried, never another route.
    static func perform(_ action: HaejoLiveAction, epoch: String, obsID: String, io: HaejoLiveIO) -> [String: Any] {
        func refused(_ code: String) -> [String: Any] {
            reply(action, epoch: epoch, obsID: obsID, outcome: "not_started", error: code)
        }
        func failed(_ result: AXError) -> [String: Any] {
            let effect = HaejoLive.failureEffect(result)
            return reply(action, epoch: epoch, obsID: obsID, outcome: effect == "not_started" ? "not_started" : "unknown",
                         error: "live_dispatch_failed", effect: effect)
        }
        switch action {
        case .setAmount(_, let digits):
            if io.needsFocus && !io.isFocused() {
                // Directly before the quiet focus.
                if let problem = io.recheck() { return refused(problem) }
                if let problem = io.halted() { return refused(problem) }
                // A focus cut short by a halt reports the halt.
                guard io.focusQuietly() else { return refused(io.halted() ?? "live_focus_unavailable") }
                guard !io.activated() else { return refused("live_focus_activated") }
                guard io.focusIsExact() else { return refused("live_focus_changed") }
            }
            // Directly before the one write: everything again, focus last.
            if let problem = io.recheck() { return refused(problem) }
            if io.needsFocus, !io.focusIsExact() { return refused("live_focus_changed") }
            if io.activated() { return refused("live_focus_activated") }
            // A stop during the focus or activation reads still wins.
            if let problem = io.halted() { return refused(problem) }
            let result = io.write(digits)
            guard result == .success else { return failed(result) }
            let matched = io.settle(0.4) { io.read() == digits }
            return reply(action, epoch: epoch, obsID: obsID, outcome: matched ? "verified" : "dispatched")
        case .press:
            // Directly before the one press.
            if let problem = io.recheck() { return refused(problem) }
            if let problem = io.halted() { return refused(problem) }
            let result = io.press()
            guard result == .success else { return failed(result) }
            // Delivered, never "verified": receipt is the fixture's own ledger.
            return reply(action, epoch: epoch, obsID: obsID, outcome: "dispatched")
        case .scrollVertical:
            // Only `HaejoLiveScroll.perform` addresses a scroll bar.
            return refused("live_action_not_allowed")
        }
    }
}

// MARK: - Locate-only pointer

/// Where the person's pointer is, sampled once, for display only. Nothing in
/// a binding or an input depends on it.
enum HaejoLivePointer {
    static func accept(_ point: CGPoint?, window: CGRect) -> CGPoint? {
        guard let point, point.x.isFinite, point.y.isFinite, HaejoLive.validFrame(window),
              window.width > 0, window.height > 0, window.contains(point) else { return nil }
        return point
    }

    /// `over` answers whether the element on top at the point belongs to the
    /// scoped window; it is asked only for a point inside it.
    static func sample(window: CGRect, location: () -> CGPoint? = { CGEvent(source: nil)?.location },
                       over: (CGPoint) -> Bool) -> CGPoint? {
        guard let point = accept(location(), window: window), over(point) else { return nil }
        return point
    }

    /// Whether what is truly on top at `point` is the scoped app's element in
    /// the scoped window. `hit` is one positional question asked of the whole
    /// screen, so a Haejo panel, a menu or another window in front answers for
    /// itself. Its owner is checked before anything is read from it; only a
    /// hit owned by `pid` has its window read (`inWindow`), once.
    static func topmost<Element>(at point: CGPoint, pid: pid_t, hit: (CGPoint) -> Element?,
                                 owner: (Element) -> pid_t?, inWindow: (Element) -> Bool) -> Bool {
        guard pid > 0, let element = hit(point), let found = owner(element), found == pid else { return false }
        return inWindow(element)
    }

    /// The element on top at a screen point, from the system-wide element.
    /// No attribute is read here.
    static func systemHit(_ point: CGPoint) -> AXUIElement? {
        var hit: AXUIElement?
        guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(point.x), Float(point.y),
                                               &hit) == .success else { return nil }
        return hit
    }

    static func owner(_ element: AXUIElement) -> pid_t? {
        var pid: pid_t = 0
        guard AXUIElementGetPid(element, &pid) == .success, pid > 0 else { return nil }
        return pid
    }
}

// MARK: - Reading an element (AX)

enum HaejoLiveReader {
    /// No AXValue here: content is read only from a text field that could
    /// be an amount field, never from every element.
    static let attributes = ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXDOMIdentifier", "AXIdentifier",
                             "AXPosition", "AXSize", "AXFocused", "AXEnabled"]
    /// Per element: a slow app makes the snapshot incomplete, not slow.
    static let messagingTimeout: Float = 0.25
    static let minimumTimeout: Float = 0.001

    /// One round trip for the attributes, then the settable/press checks only
    /// where eligibility could need them (`detail`). nil when unreadable.
    static func facts(_ element: AXUIElement, detail: Bool = true, timeout: Float = messagingTimeout) -> HaejoLiveFacts? {
        bounded(element, timeout: timeout) { unboundedFacts(element, detail: detail) }
    }

    /// The short timeout holds for these reads only: the same element is the
    /// one a later write or press addresses, at the ordinary timeout. Never
    /// longer than `messagingTimeout`, never 0 (the app default); a budget
    /// that rounds to nothing or is not a number gets the shortest wait.
    static func bounded<T>(_ element: AXUIElement, timeout: Float = messagingTimeout, _ body: () -> T) -> T {
        let timeout = timeout.isFinite ? min(max(timeout, minimumTimeout), messagingTimeout) : minimumTimeout
        _ = AXUIElementSetMessagingTimeout(element, timeout)
        defer { _ = AXUIElementSetMessagingTimeout(element, 0) }
        return body()
    }

    typealias Up = HaejoLiveAncestry.Up<AXUIElement>
    /// One step of the path to the application: this node's role and parent.
    /// Only "no parent" (no value, or the attribute not supported) is the top.
    static func roleAndParent(_ element: AXUIElement, timeout: Float = messagingTimeout) -> (role: String?, up: Up) {
        bounded(element, timeout: timeout) {
            var role: CFTypeRef?, parent: CFTypeRef?
            let roleRead = AXUIElementCopyAttributeValue(element, kAXRoleAttribute as CFString, &role)
            let text = roleRead == .success ? role as? String : nil
            switch AXUIElementCopyAttributeValue(element, kAXParentAttribute as CFString, &parent) {
            case .success:
                guard let parent, CFGetTypeID(parent) == AXUIElementGetTypeID() else { return (text, .failed) }
                return (text, .parent(parent as! AXUIElement))
            case .noValue, .attributeUnsupported:
                return (text, .top)
            default:
                return (text, .failed)
            }
        }
    }

    /// A node's frame in one round trip; nil when either part is unreadable
    /// or the rectangle is not finite and bounded.
    static func frame(_ element: AXUIElement, timeout: Float) -> CGRect? {
        bounded(element, timeout: timeout) {
            var raw: CFArray?
            guard AXUIElementCopyMultipleAttributeValues(element, ["AXPosition", "AXSize"] as CFArray,
                                                         AXCopyMultipleAttributeOptions(rawValue: 0), &raw) == .success,
                  let values = raw as? [Any], values.count == 2 else { return nil }
            let p = values[0] as CFTypeRef, s = values[1] as CFTypeRef
            guard CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID() else { return nil }
            var origin = CGPoint.zero, size = CGSize.zero
            guard AXValueGetValue(p as! AXValue, .cgPoint, &origin), AXValueGetValue(s as! AXValue, .cgSize, &size) else { return nil }
            let frame = CGRect(origin: origin, size: size)
            return HaejoLive.validFrame(frame) ? frame : nil
        }
    }

    /// A web area's AXURL as read (URL or string), within `timeout`.
    static func page(_ element: AXUIElement, timeout: Float) -> String? {
        bounded(element, timeout: timeout) {
            var raw: CFTypeRef?
            guard AXUIElementCopyAttributeValue(element, "AXURL" as CFString, &raw) == .success else { return nil }
            return (raw as? URL)?.absoluteString ?? (raw as? String)
        }
    }

    /// The AX reads behind `HaejoLiveAncestry.context` for the pinned window.
    static func ancestry(window: AXUIElement) -> HaejoLiveAncestry.Reader<AXUIElement> {
        HaejoLiveAncestry.Reader(
            step: { roleAndParent($0, timeout: $1) },
            isWindow: { CFEqual($0, window) },
            same: { CFEqual($0, $1) },
            identity: { Int(bitPattern: UInt(CFHash($0))) },
            page: { page($0, timeout: $1) },
            frame: { frame($0, timeout: $1) })
    }

    /// The AX reads behind `HaejoLiveHit.judge` for the pinned window: the
    /// target app's own element at a point (the application element, never
    /// the system-wide one), its owner, and parent reads kept for the pass.
    static func hitProbe(pid: pid_t, window: AXUIElement) -> HaejoLiveHit.Probe<AXUIElement> {
        HaejoLiveHit.Probe(
            hit: { point, timeout in
                // Its own application element for each question, so the
                // short timeout set here is on no element any other read
                // uses, and is put back to the default right after. A
                // timeout that did not take would leave the default (seconds
                // long): then nothing is asked.
                guard timeout.isFinite, timeout > 0 else { return nil }
                let app = AXUIElementCreateApplication(pid)
                guard AXUIElementSetMessagingTimeout(app, min(max(timeout, minimumTimeout), messagingTimeout)) == .success
                else { return nil }
                defer { _ = AXUIElementSetMessagingTimeout(app, 0) }
                var found: AXUIElement?
                guard AXUIElementCopyElementAtPosition(app, Float(point.x), Float(point.y), &found) == .success
                else { return nil }
                return found
            },
            owner: { HaejoLivePointer.owner($0) },
            reader: ancestry(window: window).memoized(),
            subrole: { node, timeout in
                bounded(node, timeout: timeout) { () -> String? in
                    var raw: CFTypeRef?
                    guard AXUIElementCopyAttributeValue(node, kAXSubroleAttribute as CFString, &raw) == .success
                    else { return nil }
                    return raw as? String
                }
            })
    }

    private static func unboundedFacts(_ element: AXUIElement, detail: Bool) -> HaejoLiveFacts? {
        var raw: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(element, attributes as CFArray,
                                                     AXCopyMultipleAttributeOptions(rawValue: 0), &raw) == .success,
              let values = raw as? [Any], values.count == attributes.count else { return nil }
        func text(_ i: Int) -> String { values[i] as? String ?? "" }
        func flag(_ i: Int) -> Bool {
            guard let n = values[i] as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID() else { return false }
            return n.boolValue
        }
        func ax(_ i: Int) -> AXValue? {
            let v = values[i] as CFTypeRef
            return CFGetTypeID(v) == AXValueGetTypeID() ? (v as! AXValue) : nil
        }
        var facts = HaejoLiveFacts()
        facts.role = text(0); facts.subrole = text(1); facts.title = text(2); facts.description = text(3)
        facts.identifier = text(4).isEmpty ? text(5) : text(4)
        var origin = CGPoint.zero, size = CGSize.zero
        if let p = ax(6), let s = ax(7), AXValueGetValue(p, .cgPoint, &origin), AXValueGetValue(s, .cgSize, &size) {
            let frame = CGRect(origin: origin, size: size)
            if HaejoLive.validFrame(frame) { facts.frame = frame }
        }
        facts.focused = flag(8); facts.enabled = flag(9)
        guard detail, facts.candidate else { return facts }
        if facts.role == "AXTextField" {
            var value: CFTypeRef?
            if AXUIElementCopyAttributeValue(element, kAXValueAttribute as CFString, &value) == .success,
               let text = value as? String, text.count <= HaejoLive.maxValueCharacters { facts.value = text }
            var settable = DarwinBoolean(false)
            facts.valueSettable = AXUIElementIsAttributeSettable(element, kAXValueAttribute as CFString, &settable) == .success
                && settable.boolValue
        }
        if facts.role == "AXButton" {
            var names: CFArray?
            facts.pressable = AXUIElementCopyActionNames(element, &names) == .success
                && (names as? [String] ?? []).contains(kAXPressAction as String)
        }
        return facts
    }
}

// MARK: - Other windows over the control (R3)

/// What the window server shows over the confirmed control, judged directly
/// before the one input. Only the pinned window and the windows in front of
/// it count, from six keys of each row: number, owner, layer, alpha, bounds
/// and the on-screen flag. No name, title or image is read, nothing is kept
/// or logged. No window is excepted: another app's, the target app's own
/// and Haejo's own panel, ring or badges all cover. A window whose bounds
/// only touch the control's edge does not. Anything unreadable refuses.
/// The one passive full-display Dock row of macOS 27 is the only row that
/// may be disregarded, under the strict rule of `screened` (R4).
enum HaejoLiveCover {
    /// Only `.clear` lets an input through.
    enum Verdict: String, Equatable { case clear, covered, unknown }

    /// One row as read. nil fields were missing or malformed.
    struct Row: Equatable {
        var number: UInt32?
        var pid: Int32?
        var layer: Int?
        /// In 0...1; anything else is nil.
        var alpha: Double?
        var bounds: CGRect?
        /// Only a CFBoolean; a number 0 or any other value is nil, never false.
        var onscreen: Bool?
    }

    /// The six keys read, and no other.
    static let keys: [String] = [kCGWindowNumber as String, kCGWindowOwnerPID as String, kCGWindowLayer as String,
                                 kCGWindowAlpha as String, kCGWindowBounds as String, kCGWindowIsOnscreen as String]
    /// Below this a row draws nothing (as `LiveOverlayPolicy.minimumAlpha`).
    static let minimumAlpha = 0.01
    static let maximumCoordinate: CGFloat = 100_000
    /// Window server and AX frames may differ by rounding.
    static let tolerance: CGFloat = 1
    /// A scroll area is judged at its centre: a square of at most this side.
    static let coreSide: CGFloat = 48
    /// More rows than this in front of the pinned window: unknown.
    static let maxRows = 4096

    static func usable(_ rect: CGRect) -> Bool {
        guard !rect.isNull, !rect.isInfinite else { return false }
        let values = [rect.origin.x, rect.origin.y, rect.width, rect.height]
        return values.allSatisfy { $0.isFinite && abs($0) < maximumCoordinate } && rect.width > 0 && rect.height > 0
    }

    static func row(_ raw: [String: Any]) -> Row {
        var row = Row()
        if let n = HaejoLive.wholeNumber(raw[keys[0]]), n > 0, n <= Int(UInt32.max) { row.number = UInt32(n) }
        if let n = HaejoLive.wholeNumber(raw[keys[1]]), n > 0, n <= Int(Int32.max) { row.pid = Int32(n) }
        if let n = HaejoLive.wholeNumber(raw[keys[2]]), (Int(CGWindowLevelForKey(.minimumWindow))...Int(CGWindowLevelForKey(.maximumWindow))).contains(n) { row.layer = n }
        if let n = raw[keys[3]] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() {
            let value = n.doubleValue
            if value.isFinite, value >= 0, value <= 1 { row.alpha = value }
        }
        if let dictionary = raw[keys[4]] as? NSDictionary,
           let rect = CGRect(dictionaryRepresentation: dictionary as CFDictionary), usable(rect) { row.bounds = rect }
        if let flag = raw[keys[5]] as? NSNumber, CFGetTypeID(flag) == CFBooleanGetTypeID() { row.onscreen = flag.boolValue }
        return row
    }

    /// `rows`: the pinned window and every window in front of it, front to
    /// back. `areas`: what the card names, global top-left points, each
    /// inside the pinned window. `.unknown`: no list, the pinned window not
    /// there exactly once, not the pinned app's, not a visible normal window,
    /// or an area unusable or outside it. `.covered`: a row in front that may
    /// draw (on screen unless it says false, alpha unless below
    /// `minimumAlpha`) overlaps an area with some width and height, or a row
    /// in front whose number, owner, layer or bounds cannot be read.
    /// With the reads the helper installed at launch (`install`); none
    /// installed (every synthetic check): exactly the R3 judgement.
    static func verdict(rows: [[String: Any]]?, windowID: UInt32, pid: Int32, areas: [CGRect]) -> Verdict {
        verdict(rows: rows, windowID: windowID, pid: pid, areas: areas, reads: installed)
    }

    /// `reads` nil: the R3 judgement alone. Otherwise a `.covered` verdict
    /// is asked again under the passive Dock rule (`screened`), with the
    /// same rows given again as the confirmation: synthetic checks only.
    /// The helper asks `verdict(list:)`, whose confirmation is a fresh read.
    static func verdict(rows: [[String: Any]]?, windowID: UInt32, pid: Int32, areas: [CGRect],
                        reads: DockReads?) -> Verdict {
        screened(rows: rows, windowID: windowID, pid: pid, areas: areas, reads: reads, relist: { rows },
                 stopped: { false })
    }

    /// The verdict as the scroll reader asks it: `list` read once, and only
    /// a second look under the passive Dock rule reads it once more, fresh,
    /// as its confirmation (as `clear`). With the installed reads.
    static func verdict(list: () -> [[String: Any]]?, windowID: UInt32, pid: Int32, areas: [CGRect]) -> Verdict {
        verdict(list: list, windowID: windowID, pid: pid, areas: areas, reads: installed)
    }

    static func verdict(list: () -> [[String: Any]]?, windowID: UInt32, pid: Int32, areas: [CGRect],
                        reads: DockReads?) -> Verdict {
        let rows = list()
        return screened(rows: rows, windowID: windowID, pid: pid, areas: areas, reads: reads, relist: list,
                        stopped: { false })
    }

    /// The R3 judgement, and with a `platform` the one passive Dock row it
    /// may disregard (`passiveDockRow`). `dockRow`: that row's number when
    /// it overlapped an area and was disregarded; `frame`: the pinned
    /// window's bounds as listed.
    struct Judgement: Equatable {
        var verdict: Verdict
        var dockRow: UInt32? = nil
        var frame: CGRect? = nil
    }

    static func judge(rows: [[String: Any]]?, windowID: UInt32, pid: Int32, areas: [CGRect],
                      platform: Platform?) -> Judgement {
        let unknown = Judgement(verdict: .unknown), covered = Judgement(verdict: .covered)
        guard let rows, rows.count <= maxRows, windowID != 0, pid > 0,
              !areas.isEmpty, areas.allSatisfy(usable) else { return unknown }
        let read = rows.map(row)
        let at = read.indices.filter { read[$0].number == windowID }
        guard at.count == 1, let index = at.first else { return unknown }
        let pinned = read[index]
        guard pinned.pid == pid, pinned.layer == 0, pinned.onscreen == true,
              let alpha = pinned.alpha, alpha >= minimumAlpha, let frame = pinned.bounds else { return unknown }
        let room = frame.insetBy(dx: -tolerance, dy: -tolerance)
        guard areas.allSatisfy({ room.contains($0) }) else { return unknown }
        let front = Array(read[..<index])
        let passive = platform.flatMap { passiveDockRow(front, platform: $0, pid: pid, areas: areas) }
        var disregarded: UInt32? = nil
        for (offset, above) in front.enumerated() {
            guard above.number != nil, above.pid != nil, above.layer != nil, let bounds = above.bounds else {
                return covered
            }
            if above.onscreen == false { continue }
            if let alpha = above.alpha, alpha < minimumAlpha { continue }
            for area in areas {
                let overlap = bounds.intersection(area)
                if !overlap.isNull, overlap.width > 0, overlap.height > 0 {
                    guard offset == passive else { return covered }
                    disregarded = above.number
                }
            }
        }
        return Judgement(verdict: .clear, dockRow: disregarded, frame: frame)
    }

    // MARK: R4: the passive full-screen Dock row (macOS 27+)
    //
    // On macOS 27 the Dock keeps a passive window at the Dock layer that
    // spans a whole display, in front of every app. R3 counts it as a cover
    // and refuses every live input. Only that one row may be disregarded,
    // and only when every fact below holds as read fresh; on any doubt it
    // covers as before. Disregarding it is never enough by itself: every
    // probe point of every area must then be answered by the whole screen
    // with the pinned window, and the rows and facts read again must judge
    // the same. Every other gate (front, scope, app hits, binding) stays.

    /// The Dock process as read fresh just before the rule is asked.
    struct Dock: Equatable {
        /// Running apps with the Dock's bundle id; exactly one may pass.
        var processes: Int = 0
        var pid: Int32? = nil
        var bundleID: String? = nil
        var bundlePath: String? = nil
        /// As the running app names it, and as the kernel names the pid's image.
        var executablePath: String? = nil
        var processPath: String? = nil
        var terminated: Bool? = nil
        var active: Bool? = nil
    }

    /// One display in global top-left points: its whole frame, and its work
    /// area without the menu bar and the physical Dock.
    struct Display: Equatable {
        var frame: CGRect
        var work: CGRect
    }

    struct Platform: Equatable {
        /// The running system's major version.
        var major: Int
        /// The front process as read now; must be the pinned app.
        var frontPID: Int32?
        var dock: Dock
        var displays: [Display]
    }

    /// The helper's reads behind the rule (`install`).
    struct DockReads {
        var platform: () -> Platform?
        /// Whether what the whole screen shows on top at a point belongs to
        /// the pinned window `windowID` of `pid`: false for anything else,
        /// nil when it could not be told.
        var onTop: (UInt32, Int32, CGPoint) -> Bool?
        var now: () -> Double
    }

    static let dockBundle = "com.apple.dock"
    static let dockBundlePath = "/System/Library/CoreServices/Dock.app"
    static let dockExecutable = "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock"
    /// kCGDockWindowLevel.
    static let dockLayer = 20
    static let dockFirstMajor = 27
    static let maxDisplays = 16
    /// The whole second look (facts, hits, confirmation) ends within this.
    static let dockSeconds: Double = 0.75

    /// The installed-once reads. `@unchecked Sendable` because the only
    /// mutable state, `reads`, is private and every read and write of it
    /// happens under `lock` (as `HaejoLiveEpochs`); the first install wins.
    /// The reads handed out are immutable callbacks over fresh system
    /// state, called outside the lock.
    private final class Installed: @unchecked Sendable {
        private let lock = NSLock()
        private var reads: DockReads? = nil

        func install(_ new: DockReads) {
            lock.lock(); defer { lock.unlock() }
            if reads == nil { reads = new }
        }

        var current: DockReads? {
            lock.lock(); defer { lock.unlock() }
            return reads
        }
    }
    private static let box = Installed()

    /// Set once by the helper at launch; a later call changes nothing.
    static func install(_ reads: DockReads) {
        box.install(reads)
    }

    static var installed: DockReads? {
        box.current
    }

    /// An AppKit rectangle (bottom-left, from the primary display's bottom)
    /// in global top-left points.
    static func topLeft(_ rect: CGRect, primaryTop: CGFloat) -> CGRect {
        CGRect(x: rect.minX, y: primaryTop - rect.maxY, width: rect.width, height: rect.height)
    }

    /// The Dock's pid when it is the one legitimate system Dock: macOS 27 or
    /// later, exactly one process with its bundle id, the standard bundle
    /// and exact executable (as named by the app and by the kernel), a pid
    /// not the pinned app's, running, not active, and the pinned app in
    /// front. nil on anything else.
    static func dockPID(_ p: Platform, pid: Int32) -> Int32? {
        let dock = p.dock
        guard p.major >= dockFirstMajor, pid > 0, dock.processes == 1, let dockPID = dock.pid, dockPID > 0,
              dockPID != pid, dock.bundleID == dockBundle, dock.bundlePath == dockBundlePath,
              dock.executablePath == dockExecutable, dock.processPath == dockExecutable,
              dock.terminated == false, dock.active == false,
              let front = p.frontPID, front == pid, front != dockPID else { return nil }
        return dockPID
    }

    /// A display whose frame and work area are usable, the work area inside
    /// the frame. Any display: one without a menu bar (a second display) or
    /// without any chrome is still well formed; only the display holding the
    /// areas must have chrome taken out (`withChrome`).
    static func wellFormed(_ d: Display) -> Bool {
        usable(d.frame) && usable(d.work) && d.frame.contains(d.work)
    }

    /// The work area strictly smaller than the frame: the system's menu bar
    /// or physical Dock (on any edge) taken out, as AppKit reports it.
    static func withChrome(_ d: Display) -> Bool {
        wellFormed(d) && d.work != d.frame
    }

    /// The offset in `front` (the rows in front of the pinned window, front
    /// to back) of the one row that may be disregarded, or nil. The displays
    /// are well formed and apart. Every row of the legitimate Dock
    /// (`dockPID`) at the Dock layer whose bounds equal a display's frame is
    /// that display's passive row: its frame belongs to exactly one display,
    /// no display has two, and each is fully read (number, alpha exactly 1,
    /// on screen true). Exactly one display's work area holds every area
    /// (none across displays); it has chrome taken out (`withChrome`) and
    /// exactly one such row, and only that row is returned. A row on another
    /// display never grants anything: it is not returned, and if it overlapped
    /// an area R3 would still cover.
    static func passiveDockRow(_ front: [Row], platform p: Platform, pid: Int32, areas: [CGRect]) -> Int? {
        guard let dock = dockPID(p, pid: pid), !p.displays.isEmpty, p.displays.count <= maxDisplays,
              p.displays.allSatisfy(wellFormed) else { return nil }
        for i in p.displays.indices {
            for j in p.displays.indices where j > i {
                let overlap = p.displays[i].frame.intersection(p.displays[j].frame)
                if !overlap.isNull, overlap.width > 0, overlap.height > 0 { return nil }
            }
        }
        let rows = front.indices.filter { i in
            guard front[i].pid == dock, front[i].layer == dockLayer, let bounds = front[i].bounds else { return false }
            return p.displays.contains { $0.frame == bounds }
        }
        var taken: [CGRect] = []
        for i in rows {
            let candidate = front[i]
            guard candidate.number != nil, candidate.alpha == 1, candidate.onscreen == true,
                  let bounds = candidate.bounds, !taken.contains(bounds),
                  p.displays.filter({ $0.frame == bounds }).count == 1 else { return nil }
            taken.append(bounds)
        }
        let holding = p.displays.filter { d in areas.allSatisfy { d.work.contains($0) } }
        guard holding.count == 1, let affected = holding.first, withChrome(affected) else { return nil }
        let full = rows.filter { front[$0].bounds == affected.frame }
        guard full.count == 1, let at = full.first else { return nil }
        guard let bounds = front[at].bounds else { return nil }
        let matching = p.displays.filter { $0.frame == bounds }
        guard matching.count == 1, let display = matching.first, display == affected,
              areas.allSatisfy({ display.work.contains($0) }) else { return nil }
        return at
    }

    /// The R3 verdict, and only when it is `.covered` and `reads` are given,
    /// a second look: the platform read fresh, the judgement with the
    /// passive Dock rule `.clear` having disregarded that row, then the whole
    /// screen asked at all `HaejoLiveHit.fullPoints` points of every area
    /// (each must answer with the pinned window; false covers, nil or a stop
    /// is unknown), then the rows (`relist`) and platform read again and
    /// judged the same, all within `dockSeconds`. Anything else refuses.
    static func screened(rows: [[String: Any]]?, windowID: UInt32, pid: Int32, areas: [CGRect], reads: DockReads?,
                         relist: () -> [[String: Any]]?, stopped: () -> Bool) -> Verdict {
        let plain = judge(rows: rows, windowID: windowID, pid: pid, areas: areas, platform: nil)
        guard plain.verdict == .covered, let reads else { return plain.verdict }
        let start = reads.now()
        func late() -> Bool { stopped() || !(reads.now() - start <= dockSeconds) }
        guard !late(), let first = reads.platform(), !late() else { return .covered }
        let seen = judge(rows: rows, windowID: windowID, pid: pid, areas: areas, platform: first)
        guard seen.verdict == .clear, seen.dockRow != nil, let frame = seen.frame else {
            return seen.verdict == .clear ? .unknown : seen.verdict
        }
        var points: [CGPoint] = []
        for area in areas {
            let some = HaejoLiveHit.points(area, window: frame, viewport: .none, full: true)
            guard some.count == HaejoLiveHit.fullPoints else { return .unknown }
            points += some
        }
        for point in points {
            guard !late() else { return .unknown }
            let shown = reads.onTop(windowID, pid, point)
            guard !late(), let shown else { return .unknown }
            guard shown else { return .covered }
        }
        let rowsNow = relist()
        guard !late(), let second = reads.platform(), !late(), second == first else { return .unknown }
        let again = judge(rows: rowsNow, windowID: windowID, pid: pid, areas: areas, platform: second)
        guard again == seen else { return again.verdict == .covered ? .covered : .unknown }
        return .clear
    }

    /// The areas of a confirmed amount (Flow too) or submit: the whole
    /// control, and for a submit also its paired amount field. nil when one
    /// is missing; a scroll is never judged here.
    static func controlAreas(kind: HaejoLiveKind, control: CGRect?, paired: CGRect?) -> [CGRect]? {
        guard let control else { return nil }
        switch kind {
        case .amount: return [control]
        case .submit: return paired.map { [control, $0] }
        case .scroll: return nil
        }
    }

    /// A scroll area's centred square, at most `coreSide` and never larger
    /// than the area. nil for an unusable area.
    static func core(of area: CGRect?) -> CGRect? {
        guard let area, usable(area) else { return nil }
        let side = min(coreSide, area.width, area.height)
        return CGRect(x: area.midX - side / 2, y: area.midY - side / 2, width: side, height: side)
    }

    /// The check as the guard asks it: refused when stopped before or after
    /// the one list read, when there are no areas, or unless `.clear`.
    /// With the reads the helper installed (`install`); none: R3 exactly.
    static func clear(windowID: UInt32, pid: Int32, areas: [CGRect]?, list: () -> [[String: Any]]?,
                      stopped: () -> Bool) -> Bool {
        clear(windowID: windowID, pid: pid, areas: areas, list: list, reads: installed, stopped: stopped)
    }

    /// The list is read once; only a second look under the passive Dock
    /// rule (`screened`) reads it once more, as its fresh confirmation.
    static func clear(windowID: UInt32, pid: Int32, areas: [CGRect]?, list: () -> [[String: Any]]?,
                      reads: DockReads?, stopped: () -> Bool) -> Bool {
        guard let areas, !stopped() else { return false }
        let rows = list()
        guard !stopped() else { return false }
        let verdict = screened(rows: rows, windowID: windowID, pid: pid, areas: areas, reads: reads,
                               relist: list, stopped: stopped)
        guard !stopped() else { return false }
        return verdict == .clear
    }
}

// MARK: - Vertical scroll of the one main area (R3)

/// One vertical scroll: the pinned window's one main scroll area, its one
/// vertical bar's AXValue set once to 0, 1000, or the current position
/// ±100 (thousandths), behind the same card, recheck and stop as every live
/// input. Judged on structure and geometry only. No label, value text or
/// address leaves this enum; a web page's address is hashed, never sent.
/// A scroll observation serves `scroll_vertical` alone: it has no items and
/// is never complete, and an ordinary observation has no scroll block.
enum HaejoLiveScroll {
    static let flagKey = "live_scroll"
    static let actionName = "scroll_vertical"
    static let capability = "live.scroll_v1"
    /// "조금": a tenth of the bar's range, in thousandths.
    static let step = 100
    static let span = 1000
    /// Read back within this many thousandths of the target: verified.
    static let tolerance = 10
    /// The main area's own direct children (its bars, content, rulers). A
    /// native NSScrollView can list some fifty. More: unreadable.
    static let maxChildren = 160
    static let maxIndex = 99_999
    static let maxPageBytes = 8192
    /// The main area covers at least this share of the window's area.
    static let minimumShare: CGFloat = 0.5
    static let areaRole = "AXScrollArea"
    static let barRole = "AXScrollBar"
    static let vertical = "AXVerticalOrientation"
    static let horizontal = "AXHorizontalOrientation"
    /// On the area's path to the window: a layer whose content is not the window's own.
    static let layers: Set<String> = ["AXSheet", "AXPopover", "AXMenu", "AXDrawer"]

    enum Status: String, CaseIterable {
        case ready, none, ambiguous, nested, covered, unreadable, incomplete
        case notFront = "not_front"
    }

    /// What one ready area was read as. Only index, frame and position go
    /// on the wire; the rest is hashed.
    struct Facts: Equatable {
        var index: Int
        var areaFrame: CGRect
        var areaIdentity: Int
        var barFrame: CGRect
        var barIdentity: Int
        var position: Int
        /// The area's one web area's address; nil for native content.
        var page: String?
    }

    struct Block: Equatable {
        var status: Status
        var facts: Facts? = nil
        var binding = ""
        var ready: Bool { status == .ready && facts != nil && HaejoLive.binding(binding) != nil }
    }

    /// The private observe flag: exactly JSON true.
    static func flag(_ raw: Any?) -> Bool {
        guard let number = raw as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return false }
        return number.boolValue
    }

    /// A bar's AXValue as thousandths: a CFNumber (never a boolean), finite, in [0, 1].
    static func position(_ raw: CFTypeRef?) -> Int? {
        guard let raw, CFGetTypeID(raw) == CFNumberGetTypeID() else { return nil }
        let value = (raw as! NSNumber).doubleValue
        guard value.isFinite, value >= 0, value <= 1 else { return nil }
        return Int((value * Double(span)).rounded())
    }

    /// The only targets: top (0), bottom (1000) or one step from `from`,
    /// never `from` itself. Every layer asks the same.
    static func legal(from: Int, to: Int) -> Bool {
        guard (0...span).contains(from), (0...span).contains(to), from != to else { return false }
        return to == 0 || to == span || to == from + step || to == from - step
    }

    static func verified(from: Int, to: Int, after: Int?) -> Bool {
        guard let after else { return false }
        return abs(after - to) <= tolerance && after != from
    }

    /// The walk's scroll areas as `observe` takes them: strictly ascending,
    /// distinct indices into a list of `count` nodes, all on the wire's
    /// range. nil (an incomplete walk) or anything else: nil, before any
    /// index is used.
    static func validAreas(_ areas: [Int]?, count: Int) -> [Int]? {
        guard let areas, (0...(maxIndex + 1)).contains(count), areas.count <= count else { return nil }
        var previous = -1
        for index in areas {
            guard index > previous, index < count, index <= maxIndex else { return nil }
            previous = index
        }
        return areas
    }

    // MARK: The structural walk (scroll observation only)
    //
    // The pinned window's whole subtree, read for structure alone: per node
    // its role and its child list in one bounded message, and its process
    // (no message). Nothing else: no label, value, title, address, action
    // or frame, no tree text. Every AXScrollArea under the window is kept.
    // Nothing is skipped or pruned (no web area, no small parent): anything
    // the walk cannot read whole in time ends it with no areas at all.

    /// The walk's own bounds; past any of them it is cut, never partial.
    static let structureSeconds: Double = 2
    static let structureNodes = 40_000
    static let structureDepth = 160
    static let structureChildren = 4_000
    static let structureAreas = 512
    /// Child lists at least this long are counted again, by a second message.
    static let structureCountAt = 256

    /// A node's child list as one read said it.
    enum StructureChildren<Node> {
        case list([Node])
        /// AXChildren unsupported or without a value: an ordinary leaf.
        case leaf
        /// A transport error, a timeout or a wrong type: proves nothing.
        case failed
    }

    struct StructureRead<Node> {
        var role: String?
        var children: StructureChildren<Node>
    }

    /// The reads behind the structural walk. Only reads; each is given the
    /// seconds it may take and never more.
    struct StructureReader<Node> {
        /// Role and children, one batched message; nil when it failed.
        var read: (Node, Float) -> StructureRead<Node>?
        /// The child count, a second message, for long lists only.
        var count: (Node, Float) -> Int?
        /// The owning process, read locally.
        var owner: (Node) -> Int32?
        /// The reads that verify Safari's one WebKit wrapper (`wrapperChild`);
        /// nil: no node of another process is ever passed.
        var wrapper: WrapperReader<Node>? = nil
        /// Buckets (CFHash) and sameness (CFEqual).
        var key: (Node) -> Int
        var same: (Node, Node) -> Bool
    }

    /// Why a walk is not whole. Kept for tests, never sent.
    enum StructureOutcome: Equatable {
        case complete
        case truncated(String)
        case unreadable(String)
        case late
        case stopped
    }

    struct Structure<Node> {
        var outcome: StructureOutcome
        /// Every AXScrollArea under the window in document order; empty
        /// unless the walk is complete.
        var areas: [Node] = []
        var nodes = 0
        var reads = 0
    }

    /// Nodes seen in this walk: an element listed twice (a cell under its
    /// row and its column) is read once, and a cycle ends there.
    final class StructureSeen<Node> {
        private var buckets: [Int: [Node]] = [:]
        private let key: (Node) -> Int
        private let same: (Node, Node) -> Bool
        init(key: @escaping (Node) -> Int, same: @escaping (Node, Node) -> Bool) { self.key = key; self.same = same }
        /// true when newly seen.
        func insert(_ node: Node) -> Bool {
            let k = key(node)
            if buckets[k]?.contains(where: { same($0, node) }) == true { return false }
            buckets[k, default: []].append(node)
            return true
        }
    }

    // MARK: Safari's one WebKit wrapper (structure only)
    //
    // On macOS 27 Safari's window lists, between its tab group and its main
    // scroll area, exactly one AXGroup that the system WebKit WebContent
    // process answers for. The walk may pass through that one group, and
    // nothing else of another process, only when all of this is read fresh,
    // each read bounded, in this walk and again at its end:
    //   - the target is exactly Safari and the group's owner exactly the
    //     system WebContent (kernel image path and its real path);
    //   - the group sits at exactly `wrapperDepth`, on the walk's own path
    //     AXWindow (pinned) > AXSplitGroup > AXTabGroup > AXGroup, each of
    //     them Safari's and each one's AXParent the one above, the window's
    //     parent Safari's AXApplication;
    //   - the group is an AXGroup whose AXParent, AXWindow and
    //     AXTopLevelUIElement are as above and whose frame is the window's
    //     exactly;
    //   - its only child is Safari's AXScrollArea whose AXParent is the group
    //     and AXWindow the pinned window, and whose children are exactly one
    //     Safari AXWebArea and one Safari AXScrollBar, each its own;
    //   - both child lists read the same again.
    // The group is never an area, a target or a reason for input: it is only
    // walked through (its child is walked as any node, nothing skipped).

    static let safariBundle = "com.apple.Safari"
    static let safariImage = "/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari"
    static let safariApp = "/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app"
    static let webContentImage =
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"
    static let webContentReal =
        "/System/Volumes/Preboot/Cryptexes/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"
    /// Window 0 > split group 1 > tab group 2 > group 3 > the wrapper 4.
    static let wrapperDepth = 4
    static let wrapperLineage = ["AXWindow", "AXSplitGroup", "AXTabGroup", "AXGroup"]

    /// A process's image as the kernel names it, that path resolved, and the
    /// bundle identifier (read only for Safari's own real path).
    struct ProcessImage: Equatable {
        var path: String?
        var real: String?
        var bundle: String? = nil
    }

    static func isSafari(_ image: ProcessImage?) -> Bool {
        guard let image else { return false }
        return image.path == safariImage && image.real == safariImage && image.bundle == safariBundle
    }

    /// The versioned spelling of the canonical image (same system framework).
    static let webContentVersionedImage =
        "/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"
    /// While an OS update is staged, WebContent runs from the incoming OS
    /// cryptex: kernel path and real path are both exactly this.
    static let webContentIncomingReal =
        "/System/Volumes/Preboot/Cryptexes/Incoming/OS/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"

    /// The only (kernel path, real path) pairs taken as the system
    /// WebContent: each pair exact, never mixed across pairs.
    static let webContentPairs: [(path: String, real: String)] = [
        (webContentImage, webContentReal),
        (webContentVersionedImage, webContentReal),
        (webContentReal, webContentReal),
        (webContentIncomingReal, webContentIncomingReal),
    ]

    static func isWebContent(_ image: ProcessImage?) -> Bool {
        guard let image, let path = image.path, let real = image.real else { return false }
        return webContentPairs.contains { $0.path == path && $0.real == real }
    }

    /// One bounded message: role, parent, window, top-level element, frame and children.
    struct WrapperRead<Node> {
        var role: String?
        var parent: Node?
        var window: Node?
        var topLevel: Node?
        var frame: CGRect?
        var children: StructureChildren<Node>
    }

    struct WrapperReader<Node> {
        /// The process's image, read locally (no AX message).
        var image: (Int32) -> ProcessImage?
        var read: (Node, Float) -> WrapperRead<Node>?
    }

    /// The wrapper's one child when everything above holds; nil otherwise.
    /// `ask` gives each read its bounded time and returns nil once the time
    /// is spent or a stop came (the caller tells which).
    static func wrapperChild<Node>(_ group: Node, lineage: [Node], pid: Int32, reader: StructureReader<Node>,
                                   wrapper: WrapperReader<Node>, ask: (Node) -> WrapperRead<Node>?) -> Node? {
        guard pid > 0, lineage.count == wrapperDepth, let foreign = reader.owner(group), foreign > 0, foreign != pid,
              isSafari(wrapper.image(pid)), isWebContent(wrapper.image(foreign)) else { return nil }
        let window = lineage[0]
        func same(_ a: Node?, _ b: Node) -> Bool { a.map { reader.same($0, b) } ?? false }
        func list(_ children: StructureChildren<Node>) -> [Node]? {
            if case .list(let nodes) = children { return nodes }
            return nil
        }
        // The window: its frame, and its parent Safari's application.
        guard let w = ask(window), w.role == "AXWindow", let frame = w.frame, HaejoLive.validFrame(frame),
              let app = w.parent, reader.owner(app) == pid,
              let a = ask(app), a.role == "AXApplication" else { return nil }
        // The walk's own path, each Safari's, each under the one above.
        for level in 1..<wrapperDepth {
            let node = lineage[level]
            guard reader.owner(node) == pid, let r = ask(node), r.role == wrapperLineage[level],
                  same(r.parent, lineage[level - 1]) else { return nil }
        }
        // The group itself.
        guard reader.owner(group) == foreign, let g = ask(group), g.role == "AXGroup",
              same(g.parent, lineage[wrapperDepth - 1]), same(g.window, window), same(g.topLevel, window),
              g.frame == frame, let only = list(g.children), only.count == 1, let child = only.first,
              !reader.same(child, group), !lineage.contains(where: { reader.same($0, child) }) else { return nil }
        // Its one child: Safari's scroll area, the group's and the window's.
        guard reader.owner(child) == pid, let c = ask(child), c.role == areaRole, same(c.parent, group),
              same(c.window, window), let inner = list(c.children), inner.count == 2 else { return nil }
        var roles: [String] = []
        for kid in inner {
            guard reader.owner(kid) == pid, let k = ask(kid), let role = k.role, same(k.parent, child) else { return nil }
            roles.append(role)
        }
        guard roles.sorted() == ["AXScrollBar", "AXWebArea"] else { return nil }
        // Both lists again: the same elements, in the same order.
        guard reader.owner(group) == foreign, let g2 = ask(group), let again = list(g2.children), again.count == 1,
              reader.same(again[0], child), let c2 = ask(child), let innerAgain = list(c2.children),
              innerAgain.count == inner.count, zip(innerAgain, inner).allSatisfy({ reader.same($0, $1) }),
              isWebContent(wrapper.image(foreign)), isSafari(wrapper.image(pid)) else { return nil }
        return child
    }

    /// The pinned window's subtree, depth first in document order with an
    /// explicit stack. Complete only when every node reached answered a role
    /// and its whole child list in time, belongs to `pid` (but for Safari's
    /// one verified WebKit wrapper, `wrapperChild`, verified again at the
    /// end), no bound was met, no stop came, and the window's own child list
    /// read again at the end is the one the walk began with. Anything else:
    /// no areas.
    static func collect<Node>(window: Node, pid: Int32, reader: StructureReader<Node>,
                              now: () -> Double, deadline: Double, stopped: () -> Bool) -> Structure<Node> {
        var result = Structure<Node>(outcome: .complete)
        func end(_ outcome: StructureOutcome) -> Structure<Node> {
            result.outcome = outcome; result.areas = []; return result
        }
        func budget() -> Float? { HaejoLiveAncestry.budget(now: now(), deadline: deadline) }
        func late() -> Bool { !(now() <= deadline) }
        /// One wrapper read, bounded; nil once stopped or late.
        func ask(_ node: Node) -> WrapperRead<Node>? {
            guard let wrapper = reader.wrapper, !stopped(), let timeout = budget() else { return nil }
            let read = wrapper.read(node, timeout)
            result.reads += 1
            if stopped() || late() { return nil }
            return read
        }
        /// Why a wrapper was refused: a stop or the time first, else the process.
        func refused() -> Structure<Node> {
            if stopped() { return end(.stopped) }
            if late() { return end(.late) }
            return end(.unreadable("process"))
        }
        guard pid > 0 else { return end(.unreadable("process")) }
        let seen = StructureSeen<Node>(key: reader.key, same: reader.same)
        _ = seen.insert(window)
        // `lineage`: the walk's path above a node, kept only down to the wrapper's depth.
        var stack: [(node: Node, depth: Int, lineage: [Node])] = [(window, 0, [])]
        var areas: [Node] = []
        var rootChildren: [Node] = []
        var wrapped: (group: Node, child: Node, lineage: [Node])? = nil
        while let (node, depth, lineage) = stack.popLast() {
            if stopped() { return end(.stopped) }
            guard depth <= structureDepth else { return end(.truncated("depth")) }
            guard result.nodes < structureNodes else { return end(.truncated("nodes")) }
            var throughChild: Node? = nil
            if let wrapper = reader.wrapper, wrapped == nil, depth == wrapperDepth, let owner = reader.owner(node),
               owner > 0, owner != pid {
                guard let child = wrapperChild(node, lineage: lineage, pid: pid, reader: reader, wrapper: wrapper, ask: ask)
                else { return refused() }
                wrapped = (node, child, lineage)
                throughChild = child
            } else {
                guard reader.owner(node) == pid else { return end(.unreadable("process")) }
            }
            guard let timeout = budget() else { return end(.late) }
            let read = reader.read(node, timeout)
            result.reads += 1
            if stopped() { return end(.stopped) }
            if late() { return end(.late) }
            guard let read, let role = read.role, !role.isEmpty else { return end(.unreadable("role")) }
            result.nodes += 1
            if depth == 0 {
                guard role == "AXWindow" else { return end(.unreadable("root")) }
            } else if role == areaRole {
                areas.append(node)
                guard areas.count <= structureAreas else { return end(.truncated("areas")) }
            }
            let kids: [Node]
            switch read.children {
            case .leaf: kids = []
            case .failed: return end(.unreadable("children"))
            case .list(let list): kids = list
            }
            // The wrapper as the walk reads it: still the group holding that one child.
            if let throughChild {
                guard role == "AXGroup", kids.count == 1, reader.same(kids[0], throughChild)
                else { return end(.unreadable("process")) }
            }
            guard kids.count <= structureChildren else { return end(.truncated("children")) }
            if kids.count >= structureCountAt {
                guard let timeout = budget() else { return end(.late) }
                let counted = reader.count(node, timeout)
                result.reads += 1
                if stopped() { return end(.stopped) }
                if late() { return end(.late) }
                guard counted == kids.count else { return end(.unreadable("count")) }
            }
            if depth == 0 { rootChildren = kids }
            let below = depth + 1 <= wrapperDepth ? lineage + [node] : []
            // Reversed, so the first child is read next: document order.
            for kid in kids.reversed() where seen.insert(kid) {
                stack.append((kid, depth + 1, below))
            }
            guard stack.count <= structureNodes else { return end(.truncated("stack")) }
        }
        // The window's own child list once more: a sheet, pane or area added
        // at the top while the walk ran is never missed silently.
        if stopped() { return end(.stopped) }
        guard let timeout = budget() else { return end(.late) }
        let again = reader.read(window, timeout)
        result.reads += 1
        if stopped() { return end(.stopped) }
        if late() { return end(.late) }
        guard let again, again.role == "AXWindow" else { return end(.unreadable("root")) }
        let current: [Node]
        switch again.children {
        case .leaf: current = []
        case .failed: return end(.unreadable("children"))
        case .list(let list): current = list
        }
        guard current.count == rootChildren.count, zip(current, rootChildren).allSatisfy({ reader.same($0, $1) })
        else { return end(.unreadable("changed")) }
        // A wrapper passed: everything about it once more, fresh, the same child.
        if let wrapped {
            guard let wrapper = reader.wrapper,
                  let child = wrapperChild(wrapped.group, lineage: wrapped.lineage, pid: pid, reader: reader,
                                           wrapper: wrapper, ask: ask), reader.same(child, wrapped.child)
            else { return refused() }
        }
        result.areas = areas
        return result
    }

    enum Fit: Equatable { case main, minor, straddle }

    /// Main: wholly inside the window and at least half its area. A large
    /// area that is not wholly inside is neither main nor safely minor.
    static func fit(_ frame: CGRect?, window: CGRect) -> Fit {
        guard let frame, HaejoLive.validFrame(frame), HaejoLive.wireRect(window) != nil else { return .straddle }
        let shown = frame.intersection(window)
        guard !shown.isNull, shown.width * shown.height >= window.width * window.height * minimumShare else { return .minor }
        return HaejoLiveBinding.inside(frame, window) ? .main : .straddle
    }

    /// The area's whole path to the application through the pinned window:
    /// nil when it is a native path with no scroll area or layer above the
    /// area; `.nested` under another scroll area or inside a page;
    /// `.unreadable` for a layer or a path that was not read whole.
    static func pathStatus(_ steps: [HaejoLiveAncestry.Step]) -> Status? {
        switch HaejoLiveAncestry.evaluate(steps) {
        case .unknown: return .unreadable
        case .web: return .nested
        case .native: break
        }
        guard case .node(let first?, false)? = steps.first, first == areaRole else { return .unreadable }
        for step in steps.dropFirst() {
            guard case .node(let role?, let scopedWindow) = step else { continue }
            if scopedWindow { break }
            if role == areaRole { return .nested }
            if layers.contains(role) { return .unreadable }
        }
        return nil
    }

    /// One bar's reads: orientation, AXValue as given, settable, frame, and
    /// AXEnabled as a boolean. A bar AppKit disables (content that fits)
    /// still says settable and takes a value without moving anything, so
    /// only a positive `true` here lets it be used. nil: not read or not a
    /// boolean, never taken as enabled.
    struct BarRead {
        var orientation: String? = nil
        var value: CFTypeRef? = nil
        var settable = false
        var frame: CGRect? = nil
        var enabled: Bool? = nil
    }

    /// An AX boolean as read: a CFBoolean only (never a number, an error value or absence).
    static func boolean(_ raw: Any?) -> Bool? {
        guard let raw, CFGetTypeID(raw as CFTypeRef) == CFBooleanGetTypeID(), let number = raw as? NSNumber else { return nil }
        return number.boolValue
    }

    /// The one read back after the write: a position only while the bar's
    /// parent is still the area and the bar still says enabled.
    static func readBackPosition(parentIsArea: Bool, value: CFTypeRef?, enabled: Bool?) -> Int? {
        guard parentIsArea, enabled == true else { return nil }
        return position(value)
    }

    /// The reads behind a scroll judgement. Only reads: nothing here sets,
    /// focuses or acts. Each gets the seconds it may take.
    struct Reader<Node> {
        /// Role and parent steps, sameness, the pinned window, identity, a web area's address.
        var ancestry: HaejoLiveAncestry.Reader<Node>
        /// An area's role and frame, one round trip.
        var area: (Node, Float) -> (role: String?, frame: CGRect?)
        /// Direct children, nil when unreadable or more than `maxChildren`.
        var children: (Node, Float) -> [Node]?
        var bar: (Node, Float) -> BarRead
        var owner: (Node) -> Int32?
        /// What is truly on top at a screen point, asked of the whole screen.
        var hit: (CGPoint, Float) -> Node?
        /// The target app's own element at a point, asked of the application
        /// element within the seconds given (never a global timeout). Asked
        /// first: a busy, absent or mismatched answer ends the check before
        /// the whole-screen ask. nil: none supplied, which never passes.
        var appHit: ((CGPoint, Float) -> Node?)? = nil
        /// The window server's verdict on the area's centre square
        /// (`HaejoLiveCover.verdict` over the pinned window and every window
        /// in front of it), asked after the app's own hit and before the
        /// whole-screen one. The AX reader always sets it
        /// (`HaejoLiveScrollAX.reader`); nil is left only to synthetic
        /// readers that judge no window list.
        var windows: ((CGRect) -> HaejoLiveCover.Verdict)? = nil
        /// A node's frame (AXPosition and AXSize only), read fresh within the
        /// seconds given, never kept; nil when unreadable. Used only by the
        /// inner clipping check on the centre hit's page path. The AX reader
        /// always sets it (`HaejoLiveScrollAX.reader`); nil is left only to
        /// synthetic readers that judge no page geometry.
        var clipFrame: ((Node, Float) -> CGRect?)? = nil
    }

    // MARK: Inner clipping on the centre hit's page path
    //
    // A page can scroll a region of its own (an `overflow: auto` article)
    // that AX shows as a plain group: no AXScrollArea, no bar, one bar for
    // the whole page. Such a region at the area's centre makes "scroll the
    // page" ambiguous. Deny-only: nothing here lets a scroll through that
    // was refused before. Only frames, roles and child lists are read, never
    // a title, value, address or selection.

    /// A container counts when its part inside the area covers this share of the area.
    static let clipShare: CGFloat = 0.25
    /// Rounding slack: a child may pass its container's top or bottom by at
    /// most the larger of these (points, share of the container's height).
    static let clipSlack: CGFloat = 24
    static let clipSlackShare: CGFloat = 0.1
    /// At most this many reads (frames and child lists) for the whole check.
    static let clipReads = 400

    /// Pure: whether `container`, large inside `area`, visibly clips its
    /// children vertically (a child with height and width passes its top or
    /// its bottom by more than the slack, either way, so an inner region
    /// scrolled down or up is seen alike). Horizontal overflow is not judged.
    static func clipped(container: CGRect, children: [CGRect], area: CGRect) -> Bool {
        guard large(container, area: area) else { return false }
        let slack = max(clipSlack, container.height * clipSlackShare)
        return children.contains { child in
            child.width > 0 && child.height > 0
                && (child.minY < container.minY - slack || child.maxY > container.maxY + slack)
        }
    }

    /// Pure: the part of `frame` inside `area` covers `clipShare` of `area`.
    static func large(_ frame: CGRect, area: CGRect) -> Bool {
        guard HaejoLive.validFrame(frame), HaejoLive.wireRect(area) != nil else { return false }
        let shown = frame.intersection(area)
        guard !shown.isNull else { return false }
        return shown.width * shown.height >= area.width * area.height * clipShare
    }

    /// The centre hit's path inside the area's one web area (`web`), each
    /// node from the hit up to just below `web`, judged fresh: a large inner
    /// scroll or web area, or a large container that clips its children, is
    /// `.nested`. A path that leaves the area or reaches the window before
    /// `web` (the centre is not on the page) is nil. A read that fails or
    /// belongs to another process, a child list past `maxChildren`, or more
    /// than `clipReads` reads: `.unreadable`. Late or stopped: `.incomplete`.
    static func innerClip<Node>(hit: Node, web: Node, area: Node, areaFrame: CGRect, pid: Int32,
                                reader: Reader<Node>, frame: (Node, Float) -> CGRect?,
                                now: () -> Double, deadline: Double, stopped: () -> Bool) -> Status? {
        func late() -> Bool { stopped() || !(now() <= deadline) }
        func budget() -> Float? { stopped() ? nil : HaejoLiveAncestry.budget(now: now(), deadline: deadline) }
        var reads = 0
        func spend() -> Bool { reads += 1; return reads <= clipReads }
        // The hit's path up to the web area, nothing read past it.
        var chain: [(node: Node, role: String)] = []
        var current = hit
        while true {
            if reader.ancestry.same(current, web) { break }
            if reader.ancestry.same(current, area) || reader.ancestry.isWindow(current) { return nil }
            guard chain.count < HaejoLiveAncestry.maxDepth,
                  !chain.contains(where: { reader.ancestry.same($0.node, current) }) else { return .unreadable }
            guard spend() else { return .unreadable }
            guard let timeout = budget() else { return .incomplete }
            let (role, up) = reader.ancestry.step(current, timeout)
            if late() { return .incomplete }
            guard let role, case .parent(let parent) = up else { return .unreadable }
            chain.append((current, role))
            current = parent
        }
        for (node, role) in chain {
            guard reader.owner(node) == pid else { return .unreadable }
            guard spend() else { return .unreadable }
            guard let timeout = budget() else { return .incomplete }
            let read = frame(node, timeout)
            if late() { return .incomplete }
            guard let box = read, HaejoLive.validFrame(box) else { return .unreadable }
            guard large(box, area: areaFrame) else { continue }
            if role == areaRole || role == "AXWebArea" { return .nested }
            guard spend() else { return .unreadable }
            guard let listing = budget() else { return .incomplete }
            let kids = reader.children(node, listing)
            if late() { return .incomplete }
            guard let kids, kids.count <= maxChildren else { return .unreadable }
            var boxes: [CGRect] = []
            for kid in kids {
                guard reader.owner(kid) == pid else { return .unreadable }
                guard spend() else { return .unreadable }
                guard let timeout = budget() else { return .incomplete }
                let read = frame(kid, timeout)
                if late() { return .incomplete }
                guard let kidBox = read, HaejoLive.validFrame(kidBox) else { return .unreadable }
                boxes.append(kidBox)
            }
            if clipped(container: box, children: boxes, area: areaFrame) { return .nested }
        }
        return nil
    }

    struct Read<Node> {
        var status: Status
        var facts: Facts? = nil
        /// The one vertical bar this read found; the only element a write may address.
        var bar: Node? = nil
    }

    /// The one main area read whole, by `deadline`, with no stop: its path,
    /// its one vertical bar (parent the area, same process, value finite in
    /// [0, 1], settable), its one web area's address if any, and what is on
    /// top at its centre (the area or inside it), that last. A late or
    /// stopped read: `.incomplete`. Used by the observation and by the
    /// recheck before the write.
    static func examine<Node>(index: Int, node: Node, window: CGRect, pid: Int32, reader: Reader<Node>,
                              now: () -> Double, deadline: Double, stopped: () -> Bool) -> Read<Node> {
        func late() -> Bool { stopped() || !(now() <= deadline) }
        func budget() -> Float? { stopped() ? nil : HaejoLiveAncestry.budget(now: now(), deadline: deadline) }
        let incomplete = Read<Node>(status: .incomplete), unreadable = Read<Node>(status: .unreadable)
        guard pid > 0, (0...maxIndex).contains(index) else { return unreadable }
        guard let first = budget() else { return incomplete }
        let area = reader.area(node, first)
        if late() { return incomplete }
        guard area.role == areaRole, let areaFrame = area.frame, HaejoLive.wireRect(areaFrame) != nil,
              fit(areaFrame, window: window) == .main, reader.owner(node) == pid else { return unreadable }
        let path = HaejoLiveAncestry.read(from: node, reader: reader.ancestry, now: now, deadline: deadline, stopped: stopped)
        if late() { return incomplete }
        if let problem = pathStatus(path.steps) { return Read(status: problem) }
        guard let listing = budget() else { return incomplete }
        let kids = reader.children(node, listing)
        if late() { return incomplete }
        guard let kids, kids.count <= maxChildren else { return unreadable }
        var bars: [(node: Node, read: BarRead)] = []
        var webAreas: [Node] = []
        for kid in kids {
            guard let timeout = budget() else { return incomplete }
            let (role, up) = reader.ancestry.step(kid, timeout)
            if late() { return incomplete }
            guard let role else { return unreadable }
            if role == "AXWebArea" { webAreas.append(kid); continue }
            guard role == barRole else { continue }
            guard case .parent(let parent) = up, reader.ancestry.same(parent, node), reader.owner(kid) == pid
            else { return unreadable }
            guard let barTime = budget() else { return incomplete }
            let read = reader.bar(kid, barTime)
            if late() { return incomplete }
            if read.orientation == vertical { bars.append((kid, read)) }
            else if read.orientation != horizontal { return unreadable }
        }
        // No vertical bar: everything already fits.
        guard let bar = bars.first else { return Read(status: .none) }
        guard bars.count == 1, let enabled = bar.read.enabled else { return unreadable }
        // A disabled bar: nothing to scroll, whatever its value says.
        guard enabled else { return Read(status: .none) }
        guard let position = position(bar.read.value), bar.read.settable,
              let barFrame = bar.read.frame, HaejoLive.validFrame(barFrame), webAreas.count <= 1 else { return unreadable }
        var page: String? = nil
        if let web = webAreas.first {
            guard let timeout = budget() else { return incomplete }
            page = reader.ancestry.page(web, timeout)
            if late() { return incomplete }
            guard let text = page, !text.isEmpty, text.utf8.count <= maxPageBytes else { return unreadable }
        }
        // Last: what is on top at the area's centre. First the target app's
        // own answer, bounded per call: no answer, a late one, another owner
        // or a path that cannot be followed ends here, before the whole-screen
        // ask (which has no per-call bound of its own).
        guard let point = HaejoLiveHit.points(areaFrame, window: window, viewport: .none, full: false).first
        else { return unreadable }
        guard let appHit = reader.appHit else { return unreadable }
        guard let appTime = budget() else { return incomplete }
        let mine = appHit(point, appTime)
        if late() { return incomplete }
        guard let mine, reader.owner(mine) == pid else { return unreadable }
        switch HaejoLiveHit.within(mine, node, reader: reader.ancestry, now: now, deadline: deadline, stopped: stopped) {
        case .shown: break
        case .covered: return Read(status: .covered)
        case .unknown: return late() ? incomplete : unreadable
        }
        // On a page: the centre hit's path inside the web area, read fresh.
        // A large inner region that clips its content (a page scrolling a
        // part of its own, shown as a plain group) refuses the main scroll.
        if let web = webAreas.first, let clipFrame = reader.clipFrame {
            let inner = innerClip(hit: mine, web: web, area: node, areaFrame: areaFrame, pid: pid, reader: reader,
                                  frame: clipFrame, now: now, deadline: deadline, stopped: stopped)
            if late() { return incomplete }
            if let inner { return Read(status: inner) }
        }
        // Then the window list over the centre square, as the act's guard
        // judges it: a window in front that lets clicks through, or one
        // whose app hangs, never reaches the whole-screen ask.
        if let windows = reader.windows {
            guard let core = HaejoLiveCover.core(of: areaFrame) else { return unreadable }
            guard budget() != nil else { return incomplete }
            let verdict = windows(core)
            if late() { return incomplete }
            switch verdict {
            case .clear: break
            case .covered: return Read(status: .covered)
            case .unknown: return unreadable
            }
        }
        // Then the whole screen: another app's window or Haejo's panel answers for itself.
        guard let hitTime = budget() else { return incomplete }
        let found = reader.hit(point, hitTime)
        if late() { return incomplete }
        guard let found, let owner = reader.owner(found) else { return unreadable }
        guard owner == pid else { return Read(status: .covered) }
        switch HaejoLiveHit.within(found, node, reader: reader.ancestry, now: now, deadline: deadline, stopped: stopped) {
        case .shown: break
        case .covered: return Read(status: .covered)
        case .unknown: return late() ? incomplete : unreadable
        }
        if late() { return incomplete }
        let facts = Facts(index: index, areaFrame: areaFrame, areaIdentity: reader.ancestry.identity(node),
                          barFrame: barFrame, barIdentity: reader.ancestry.identity(bar.node), position: position, page: page)
        return Read(status: .ready, facts: facts, bar: bar.node)
    }

    /// The observation's judgement: a structural walk that was read whole
    /// (`areas` all of its scroll areas, nil when it was not), the pinned app
    /// and window in front and on screen, then exactly one main area among
    /// those areas, examined. `areas` must be strictly ascending indices into
    /// `count` nodes, checked before any is used. Nothing is read for a walk
    /// that was cut short, an index list that is not sound, or not in front.
    static func observe<Node>(areas: [Int]?, count: Int, foreground: Bool,
                              node: (Int) -> Node, window: CGRect, pid: Int32, reader: Reader<Node>,
                              now: () -> Double, deadline: Double, stopped: () -> Bool) -> Read<Node> {
        guard let hints = validAreas(areas, count: count) else { return Read(status: .incomplete) }
        guard foreground else { return Read(status: .notFront) }
        var mains: [Int] = []
        for index in hints {
            guard !stopped(), let timeout = HaejoLiveAncestry.budget(now: now(), deadline: deadline) else {
                return Read(status: .incomplete)
            }
            let area = reader.area(node(index), timeout)
            guard !stopped(), now() <= deadline else { return Read(status: .incomplete) }
            guard area.role == areaRole else { return Read(status: .unreadable) }
            switch fit(area.frame, window: window) {
            case .main: mains.append(index)
            case .minor: continue
            case .straddle: return Read(status: .unreadable)
            }
        }
        guard let only = mains.first else { return Read(status: .none) }
        guard mains.count == 1 else { return Read(status: .ambiguous) }
        return examine(index: only, node: node(only), window: window, pid: pid, reader: reader,
                       now: now, deadline: deadline, stopped: stopped)
    }

    /// After every read: the walk is still the current one and the budget
    /// held (else incomplete), and the app and window are still in front
    /// and on screen (else not_front).
    static func settle(_ status: Status, sameWalk: Bool, foreground: Bool, inTime: Bool) -> Status {
        guard sameWalk, inTime, status != .incomplete else { return .incomplete }
        return foreground ? status : .notFront
    }

    static func binding(epoch: String, scope: HaejoLiveScope, facts: Facts) -> String {
        func rect(_ frame: CGRect) -> String { HaejoLive.rect(frame).map(String.init).joined(separator: ",") }
        return HaejoLiveBinding.hash(epoch: epoch, scope: scope, kind: .scroll, parts: [
            String(facts.index), areaRole, rect(scope.windowFrame), rect(facts.areaFrame), String(facts.areaIdentity),
            barRole, vertical, rect(facts.barFrame), String(facts.barIdentity), String(facts.position),
            facts.page.map { "web:" + $0 } ?? "native"])
    }

    /// A ready block only for facts the wire can carry; anything else keeps
    /// its status (a ready read that cannot be carried is unreadable).
    static func block(epoch: String, scope: HaejoLiveScope, status: Status, facts: Facts?) -> Block {
        guard status == .ready else { return Block(status: status) }
        guard let facts, (0...maxIndex).contains(facts.index), (0...span).contains(facts.position),
              HaejoLive.wireRect(facts.areaFrame) != nil, HaejoLive.wireRect(scope.windowFrame) != nil
        else { return Block(status: .unreadable) }
        return Block(status: .ready, facts: facts, binding: binding(epoch: epoch, scope: scope, facts: facts))
    }

    static func snapshot(epoch: String, obsID: String, scope: HaejoLiveScope, status: Status, facts: Facts?) -> HaejoLiveSnapshot {
        var snapshot = HaejoLiveSnapshot(epoch: epoch, obsID: obsID, scope: scope, complete: false, items: [])
        snapshot.scroll = block(epoch: epoch, scope: scope, status: status, facts: facts)
        return snapshot
    }

    /// The `live` block of a scroll observation: the R2 base keys, never
    /// complete, no items, no pointer, and the scroll block.
    static func wire(_ snapshot: HaejoLiveSnapshot, block: Block, windowFrame: [Int]) -> [String: Any] {
        var scroll: [String: Any] = ["status": block.status == .ready ? Status.unreadable.rawValue : block.status.rawValue]
        if block.ready, let facts = block.facts, let frame = HaejoLive.wireRect(facts.areaFrame) {
            scroll = ["status": Status.ready.rawValue, "index": facts.index, "frame": frame,
                      "position": facts.position, "binding": block.binding]
        }
        return ["epoch": snapshot.epoch, "pid": Int(snapshot.scope.pid), "window_id": Int(snapshot.scope.windowID),
                "window_frame": windowFrame, "complete": false, "items": [[String: Any]](), "scroll": scroll]
    }

    /// The ordinary act a scroll is checked as in `act` (its common gates
    /// only; `liveDispatch` takes over before any ordinary scroll code).
    static func ordinary(index: Int, from: Int, to: Int) -> [String: Any] {
        ["name": "scroll", "element_index": index, "direction": to > from ? "down" : "up"]
    }

    /// That projection, and nothing else, may reach `liveDispatch` as "scroll".
    static func isOrdinaryProjection(_ action: [String: Any]) -> Bool {
        guard Set(action.keys) == ["name", "element_index", "direction"], action["name"] as? String == "scroll",
              let index = HaejoLive.wholeNumber(action["element_index"]), (0...maxIndex).contains(index),
              let direction = action["direction"] as? String else { return false }
        return direction == "up" || direction == "down"
    }

    /// Everything the scroll dispatch touches.
    struct IO {
        /// nil while the directive is still safe (the full recheck).
        var recheck: () -> String?
        /// The cheap standing conditions, no AX read.
        var halted: () -> String?
        /// The one AX write of the bar the last recheck found, thousandths.
        var write: (Int) -> AXError
        /// That bar's position as it reads now, nil unless it is still the area's.
        var read: () -> Int?
        /// The read back's bounded wait, as the amount's: it only reads.
        var settle: (Double, () -> Bool) -> Bool = HaejoLiveIO.bounded
    }

    /// The read back is repeated this long. Safari's bar says its old value
    /// for up to about 0.1 s after a write it already took.
    static let readBackSeconds: Double = 0.4

    /// Exactly one AX write of one bar's value, never retried, never another
    /// route; then only reads, until one is near the target and moved
    /// (verified) or `readBackSeconds` passed (dispatched).
    static func perform(_ action: HaejoLiveAction, from: Int, epoch: String, obsID: String, io: IO) -> [String: Any] {
        func refused(_ code: String) -> [String: Any] {
            HaejoLiveDispatch.reply(action, epoch: epoch, obsID: obsID, outcome: "not_started", error: code)
        }
        guard case .scrollVertical(_, let to) = action else { return refused("live_action_not_allowed") }
        guard legal(from: from, to: to) else { return refused("live_scroll_target_invalid") }
        // Directly before the one write: everything again, then the standing conditions.
        if let problem = io.recheck() { return refused(problem) }
        if let problem = io.halted() { return refused(problem) }
        let result = io.write(to)
        guard result == .success else {
            let effect = HaejoLive.failureEffect(result)
            return HaejoLiveDispatch.reply(action, epoch: epoch, obsID: obsID,
                                           outcome: effect == "not_started" ? "not_started" : "unknown",
                                           error: "live_dispatch_failed", effect: effect)
        }
        let moved = io.settle(readBackSeconds) { verified(from: from, to: to, after: io.read()) }
        return HaejoLiveDispatch.reply(action, epoch: epoch, obsID: obsID, outcome: moved ? "verified" : "dispatched")
    }

    /// The session's own timing (`ParallelSession.respond` adds it to a reply
    /// that took over 20 ms). Not part of the scroll act's wire.
    static let coordinationKey = "coordination_elapsed_ms"

    /// A reply as it leaves for the launcher. For an admitted `scroll_vertical`
    /// act only, the session's timing key is taken off, so the exact five-key
    /// reply stays exact however long the act took. Nothing else is touched:
    /// any other extra key stays for the launcher to refuse, and every other
    /// request's reply (observe, amount, submit, ordinary) is returned as is.
    static func wireReply(_ reply: [String: Any], request: HaejoLiveRequest) -> [String: Any] {
        guard case .scrollVertical? = request.action, reply[coordinationKey] != nil else { return reply }
        var out = reply
        out.removeValue(forKey: coordinationKey)
        return out
    }
}

/// Whether Safari has given its page to accessibility yet. A page nobody has
/// asked about is an AXGroup with no children in the tab group (then a web
/// area with none) until about 1.5 s after the first read: a walk of that is
/// whole and still shows no page, so a count or "no scroll area" would be
/// wrong. Only roles and child lists are read, and only down the path
/// AXWindow > AXSplitGroup > AXTabGroup > AXGroup … > AXScrollArea > AXWebArea.
/// Any other shape (the start page, another app) is not judged here: ready.
enum HaejoLiveWebContent {
    /// One directive's whole wait, all its looks together (previews too).
    static let waitSeconds: Double = 2.5
    /// What a look may still take to ask once when that is spent.
    static let askSeconds: Double = 0.25
    static let pollSeconds: Double = 0.05
    /// Children looked at under one node; the page is among the first.
    static let breadth = 32
    /// Groups between the tab group's own group and the scroll area.
    static let groupDepth = 4

    typealias Read<Node> = (Node) -> HaejoLiveScroll.StructureRead<Node>?

    /// true: a page is there whose content is not. So is any failed read on
    /// the way: it proves no other shape (`read` gives nil once stopped or
    /// out of time, which ends this at once).
    static func pending<Node>(window: Node, read: Read<Node>) -> Bool {
        /// nil: not read. Another role, or no children: nothing to follow.
        func kids(_ node: Node, _ role: String) -> [Node]? {
            guard let found = read(node) else { return nil }
            guard found.role == role else { return [] }
            switch found.children {
            case .failed: return nil
            case .leaf: return []
            case .list(let list): return Array(list.prefix(breadth))
            }
        }
        guard let splits = kids(window, "AXWindow") else { return true }
        for split in splits {
            guard let groups = kids(split, "AXSplitGroup") else { return true }
            for tabs in groups {
                guard let pages = kids(tabs, "AXTabGroup") else { return true }
                for node in pages {
                    guard let found = read(node) else { return true }
                    if found.role == "AXGroup", empty(found, read: read, depth: 0) { return true }
                }
            }
        }
        return false
    }

    private static func empty<Node>(_ group: HaejoLiveScroll.StructureRead<Node>, read: Read<Node>, depth: Int) -> Bool {
        guard case .list(let list) = group.children, !list.isEmpty else { return true }
        // More than one child, or too deep: not the bare path to a page.
        guard list.count == 1, depth < groupDepth else { return false }
        guard let next = read(list[0]) else { return true }
        if next.role == "AXGroup" { return empty(next, read: read, depth: depth + 1) }
        guard next.role == "AXScrollArea" else { return false }
        guard case .list(let inner) = next.children, !inner.isEmpty else { return true }
        for node in inner.prefix(breadth) {
            guard let found = read(node) else { return true }
            guard found.role == "AXWebArea" else { continue }
            if case .list(let content) = found.children, !content.isEmpty { continue }
            return true
        }
        return false
    }

    /// Reads until the page is there (true), or a stop or the time (false).
    /// The first read is what makes Safari start. `left` is the directive's
    /// remaining wait; `pending` gets the deadline its reads must keep.
    static func ready(left: inout Double, pending: (Double) -> Bool, now: () -> Double, stopped: () -> Bool,
                      pause: () -> Void) -> Bool {
        let start = now(), end = start + max(left, askSeconds)
        defer { left = max(left - (now() - start), 0) }
        while !stopped() {
            if !pending(end) { return true }
            guard now() < end else { return false }
            pause()
        }
        return false
    }
}

/// The AX reads behind `HaejoLiveScroll` (only reads, each bounded).
enum HaejoLiveScrollAX {
    static func rectangle(_ position: CFTypeRef, _ size: CFTypeRef) -> CGRect? {
        guard CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
        var origin = CGPoint.zero, extent = CGSize.zero
        guard AXValueGetValue(position as! AXValue, .cgPoint, &origin),
              AXValueGetValue(size as! AXValue, .cgSize, &extent) else { return nil }
        let frame = CGRect(origin: origin, size: extent)
        return HaejoLive.validFrame(frame) ? frame : nil
    }

    static func batch(_ element: AXUIElement, _ names: [String]) -> [Any]? {
        var raw: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(element, names as CFArray, AXCopyMultipleAttributeOptions(rawValue: 0),
                                                     &raw) == .success,
              let values = raw as? [Any], values.count == names.count else { return nil }
        return values
    }

    static func area(_ element: AXUIElement, timeout: Float) -> (role: String?, frame: CGRect?) {
        HaejoLiveReader.bounded(element, timeout: timeout) {
            guard let values = batch(element, ["AXRole", "AXPosition", "AXSize"]) else { return (nil, nil) }
            return (values[0] as? String, rectangle(values[1] as CFTypeRef, values[2] as CFTypeRef))
        }
    }

    /// At most `maxChildren + 1` asked; more than `maxChildren`: unreadable.
    static func children(_ element: AXUIElement, timeout: Float) -> [AXUIElement]? {
        HaejoLiveReader.bounded(element, timeout: timeout) {
            var raw: CFArray?
            switch AXUIElementCopyAttributeValues(element, kAXChildrenAttribute as CFString, 0,
                                                  HaejoLiveScroll.maxChildren + 1, &raw) {
            case .success:
                guard let list = raw as? [Any], list.count <= HaejoLiveScroll.maxChildren,
                      list.allSatisfy({ CFGetTypeID($0 as CFTypeRef) == AXUIElementGetTypeID() }) else { return nil }
                return list.map { $0 as! AXUIElement }
            case .noValue: return []
            default: return nil
            }
        }
    }

    static func bar(_ element: AXUIElement, timeout: Float) -> HaejoLiveScroll.BarRead {
        HaejoLiveReader.bounded(element, timeout: timeout) {
            var read = HaejoLiveScroll.BarRead()
            guard let values = batch(element, ["AXOrientation", "AXValue", "AXPosition", "AXSize", "AXEnabled"])
            else { return read }
            read.orientation = values[0] as? String
            let value = values[1] as CFTypeRef
            read.value = CFGetTypeID(value) == CFNumberGetTypeID() ? value : nil
            read.frame = rectangle(values[2] as CFTypeRef, values[3] as CFTypeRef)
            read.enabled = HaejoLiveScroll.boolean(values[4])
            var settable = DarwinBoolean(false)
            read.settable = AXUIElementIsAttributeSettable(element, "AXValue" as CFString, &settable) == .success
                && settable.boolValue
            return read
        }
    }

    /// The structural walk's one read of a node: AXRole and AXChildren in
    /// one bounded message, nothing else. A role that is absent, empty, an
    /// error or not text: nil (it proves nothing). AXChildren unsupported or
    /// without a value: a leaf. Any other error or a list holding anything
    /// but elements: failed. The walk itself cuts a list that is too long.
    static func structureRead(_ element: AXUIElement, timeout: Float) -> HaejoLiveScroll.StructureRead<AXUIElement>? {
        HaejoLiveReader.bounded(element, timeout: timeout) {
            guard let values = batch(element, ["AXRole", "AXChildren"]),
                  let role = values[0] as? String, !role.isEmpty else { return nil }
            return HaejoLiveScroll.StructureRead(role: role, children: structureChildren(values[1] as CFTypeRef))
        }
    }

    static func structureChildren(_ raw: CFTypeRef) -> HaejoLiveScroll.StructureChildren<AXUIElement> {
        if CFGetTypeID(raw) == AXValueGetTypeID() {
            var error = AXError.success
            guard AXValueGetType(raw as! AXValue) == .axError, AXValueGetValue(raw as! AXValue, .axError, &error),
                  error == .attributeUnsupported || error == .noValue else { return .failed }
            return .leaf
        }
        guard CFGetTypeID(raw) == CFArrayGetTypeID(), let list = raw as? [Any],
              list.allSatisfy({ CFGetTypeID($0 as CFTypeRef) == AXUIElementGetTypeID() }) else { return .failed }
        return .list(list.map { $0 as! AXUIElement })
    }

    /// The child count asked again, for a long list only.
    static func structureCount(_ element: AXUIElement, timeout: Float) -> Int? {
        HaejoLiveReader.bounded(element, timeout: timeout) {
            var count: CFIndex = 0
            guard AXUIElementGetAttributeValueCount(element, "AXChildren" as CFString, &count) == .success,
                  count >= 0 else { return nil }
            return count
        }
    }

    /// The structure reads, built fresh on each use (read-only, no shared
    /// stored state, so nothing non-Sendable is kept in a static).
    static var structureReader: HaejoLiveScroll.StructureReader<AXUIElement> {
        HaejoLiveScroll.StructureReader<AXUIElement>(
            read: { structureRead($0, timeout: $1) },
            count: { structureCount($0, timeout: $1) },
            owner: { HaejoLivePointer.owner($0) },
            wrapper: wrapperReader,
            key: { Int(bitPattern: CFHash($0)) },
            same: { CFEqual($0, $1) })
    }

    /// The bar's position after the write, one read, only while its parent
    /// is still the area and it still says enabled (one batched read).
    static func readBack(_ bar: AXUIElement, area: AXUIElement) -> Int? {
        HaejoLiveReader.bounded(bar) {
            guard let values = batch(bar, ["AXParent", "AXValue", "AXEnabled"]) else { return nil }
            let parent = values[0] as CFTypeRef
            let parentIsArea = CFGetTypeID(parent) == AXUIElementGetTypeID() && CFEqual(parent, area)
            return HaejoLiveScroll.readBackPosition(parentIsArea: parentIsArea, value: values[1] as CFTypeRef,
                                                    enabled: HaejoLiveScroll.boolean(values[2]))
        }
    }

    /// The reads that verify Safari's one WebKit wrapper
    /// (`HaejoLiveScroll.wrapperChild`): only reads, each bounded. Built
    /// fresh on each use (read-only, no shared stored state).
    static var wrapperReader: HaejoLiveScroll.WrapperReader<AXUIElement> {
        HaejoLiveScroll.WrapperReader<AXUIElement>(
            image: { processImage($0) },
            read: { wrapperRead($0, timeout: $1) })
    }

    /// Role, parent, window, top-level element, frame and children in one
    /// bounded message. No title, value, address or action.
    static func wrapperRead(_ element: AXUIElement, timeout: Float) -> HaejoLiveScroll.WrapperRead<AXUIElement>? {
        HaejoLiveReader.bounded(element, timeout: timeout) {
            guard let values = batch(element, ["AXRole", "AXParent", "AXWindow", "AXTopLevelUIElement",
                                               "AXPosition", "AXSize", "AXChildren"]),
                  let role = values[0] as? String, !role.isEmpty else { return nil }
            func node(_ raw: Any) -> AXUIElement? {
                CFGetTypeID(raw as CFTypeRef) == AXUIElementGetTypeID() ? (raw as! AXUIElement) : nil
            }
            return HaejoLiveScroll.WrapperRead(role: role, parent: node(values[1]), window: node(values[2]),
                                               topLevel: node(values[3]),
                                               frame: rectangle(values[4] as CFTypeRef, values[5] as CFTypeRef),
                                               children: structureChildren(values[6] as CFTypeRef))
        }
    }

    /// The kernel's image path of a process and that path resolved; the
    /// bundle identifier is read only for Safari's own real path.
    static func processImage(_ pid: Int32) -> HaejoLiveScroll.ProcessImage? {
        guard pid > 0 else { return nil }
        var buffer = [CChar](repeating: 0, count: Int(MAXPATHLEN) * 4)
        guard proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return nil }
        let path = String(cString: buffer)
        guard let resolved = realpath(path, nil) else { return HaejoLiveScroll.ProcessImage(path: path, real: nil) }
        defer { free(resolved) }
        let real = String(cString: resolved)
        var image = HaejoLiveScroll.ProcessImage(path: path, real: real)
        if real == HaejoLiveScroll.safariImage {
            image.bundle = Bundle(path: HaejoLiveScroll.safariApp)?.bundleIdentifier
        }
        return image
    }

    /// Path steps and pages as the item reads make them, kept once per pass.
    /// The target app's own hit first, bounded on its application element
    /// (R2's `hitProbe`), then the hit asked of the whole screen, as the
    /// locate-only pointer asks. No timeout is set on the system-wide element.
    /// Between the two, the window server's list (`rows`: the pinned window
    /// `windowID` and every window in front of it) judged over the centre
    /// square by `HaejoLiveCover.verdict(list:)`, the list read fresh again
    /// for any passive Dock confirmation; always set, never skipped.
    static func reader(pid: pid_t, window: AXUIElement, windowID: CGWindowID,
                       rows: @escaping () -> [[String: Any]]?) -> HaejoLiveScroll.Reader<AXUIElement> {
        let probe = HaejoLiveReader.hitProbe(pid: pid, window: window)
        return HaejoLiveScroll.Reader(
            ancestry: HaejoLiveReader.ancestry(window: window).memoized(),
            area: { area($0, timeout: $1) },
            children: { children($0, timeout: $1) },
            bar: { bar($0, timeout: $1) },
            owner: { HaejoLivePointer.owner($0) },
            hit: { point, _ in HaejoLivePointer.systemHit(point) },
            appHit: probe.hit,
            windows: { HaejoLiveCover.verdict(list: rows, windowID: windowID, pid: pid, areas: [$0]) },
            clipFrame: { clipFrame($0, timeout: $1) })
    }

    /// A node's frame for the inner clipping check: AXPosition and AXSize in
    /// one bounded message, nothing else, never kept between reads.
    static func clipFrame(_ element: AXUIElement, timeout: Float) -> CGRect? {
        HaejoLiveReader.bounded(element, timeout: timeout) {
            guard let values = batch(element, ["AXPosition", "AXSize"]) else { return nil }
            return rectangle(values[0] as CFTypeRef, values[1] as CFTypeRef)
        }
    }
}
