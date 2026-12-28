import Foundation

// Haejo Live agent mode: the person opens it on purpose, types or dictates a
// draft, picks one Tend agent and clicks send. Nothing here parses intent,
// reads the screen or sends on its own; one click sends one reviewed draft
// once, with one dispatch id and no retries. Processes live only in the
// transport. Drafts and transcripts are never logged. On a reopen of the same
// session the last agent picked by hand and queued may be shown preselected,
// only when this open's first fresh roster holds it unchanged and unambiguous;
// it is never sent to on its own and only a salted in-memory hash is kept.
// A progressive transport's confirmed agents are shown and usable while it
// keeps listing; only its complete roster may preselect or forget that memory.
// An explicit default the person pinned elsewhere (pinnedMatch) replaces that
// memory while set: it is shown picked as soon as this open's fresh listing
// confirms exactly one matching agent, never over a pick by hand, never again
// in the same open once dropped, and never sent to on its own either.
// Speech callbacks only report accepted dictation; nothing here sends from them.

struct LiveAgentDestination: Equatable, Sendable {
    let pane: String
    let agentSessionID: String
    let kind: String
    let project: String
    let session: String
    let socket: String

    /// "Codex · haejo · work · %31": kind, project folder, tmux session, pane.
    var displayName: String {
        let name = kind == "codex" ? "Codex" : kind == "claude_code" ? "Claude Code" : kind
        let folder = URL(fileURLWithPath: project).lastPathComponent
        return [name, folder, session, pane].map { LiveText.display($0, limit: 40) }
            .filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

struct LiveAgentRequest: Equatable, Sendable {
    let destination: LiveAgentDestination
    let text: String
    let execute: Bool
    let dispatchID: UUID
}

enum LiveAgentDelivery: Equatable, Sendable {
    case queued(String), unavailable, changed, uncertain
}

protocol LiveAgentTransport: Sendable {
    func destinations() async throws -> [LiveAgentDestination]
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery
}

/// One snapshot of a progressive listing: only agents already confirmed and
/// unambiguous, in a stable order. A later snapshot replaces it whole, so an
/// agent found ambiguous later is simply no longer in it.
struct LiveAgentScan: Equatable, Sendable {
    enum Progress: Equatable, Sendable {
        /// More agents may still be confirmed.
        case scanning
        /// Every listed agent answered: this list is the whole roster.
        case complete
        /// The time budget ended the listing first: this list may be only a part.
        case partial
    }

    let destinations: [LiveAgentDestination]
    let progress: Progress
}

/// Optional: a transport that can show agents as they are confirmed instead of
/// only after the whole list. `update` gets each changed `.scanning` snapshot;
/// the return value is the last one, `.complete` or `.partial`. It throws when
/// no list could be read at all, and then has never called `update`.
protocol LiveAgentProgressiveTransport: LiveAgentTransport {
    func scan(_ update: @escaping @Sendable (LiveAgentScan) async -> Void) async throws -> LiveAgentScan
}

enum LiveAgentText {
    static let limit = 2000

    enum Problem: Error, Equatable { case empty, tooLong, malformed, stopWord }

    private static let cancelWords: Set<String> = ["취소", "취소해", "취소해줘", "취소해요", "취소해주세요"]

    /// Live's exact stop words plus a bare 취소, compared the same strict way.
    static func isStop(_ text: String) -> Bool {
        if LiveText.isExactStop(text) { return true }
        guard !LiveText.isMalformed(text) else { return false }
        var compact = String(String.UnicodeScalarView(text.precomposedStringWithCompatibilityMapping.unicodeScalars
            .filter { !CharacterSet.whitespacesAndNewlines.contains($0) }))
        while let last = compact.last, last == "." || last == "!" { compact.removeLast() }
        return cancelWords.contains(compact)
    }

    /// The draft as it will be sent: only surrounding whitespace is trimmed;
    /// anything else wrong refuses it, nothing is cut.
    static func check(_ text: String) -> Result<String, Problem> {
        guard !LiveText.isMalformed(text) else { return .failure(.malformed) }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return .failure(.empty) }
        guard trimmed.unicodeScalars.count <= limit else { return .failure(.tooLong) }
        guard !isStop(trimmed) else { return .failure(.stopWord) }
        return .success(trimmed)
    }

    /// A short, display-safe form of Tend's receipt id: ASCII letters, digits,
    /// "-" and "_" only; longer ids keep their first 8 characters.
    static func receipt(_ id: String) -> String {
        let kept = String(String.UnicodeScalarView(id.unicodeScalars.filter {
            $0.isASCII && (CharacterSet.alphanumerics.contains($0) || $0 == "-" || $0 == "_")
        }))
        return kept.count <= 12 ? kept : String(kept.prefix(8)) + "…"
    }

    /// A request's own short name: the first eight lower-case hex digits of its dispatch id.
    static func shortReceipt(_ dispatchID: UUID) -> String {
        String(dispatchID.uuidString.lowercased().prefix(8))
    }
}

@MainActor final class LiveAgentSession {
    private enum Phase { case idle, preparing, listening, finalizing }

    static let armDelay: Duration = .milliseconds(600)

    var onChange: (() -> Void)?
    /// Set only while the person has pinned a default agent elsewhere: true for exactly that
    /// agent. While set, the remembered last agent is never preselected, even when the pin is
    /// missing from the roster. Only ordering of a pick on screen; never consent to send.
    var pinnedMatch: ((LiveAgentDestination) -> Bool)?
    /// Called after a successful dictation becomes the draft (the whole joined draft), for mode
    /// suggestions only. Runs before onFreshSpeech; never sends and is never consent.
    var onAcceptedSpeech: ((String) -> Void)?
    /// Called after a successful dictation that was pressed on an empty draft and released on
    /// purpose (pressEnded), with the draft it became; only if nothing changed in onAcceptedSpeech.
    /// Never called for an early final before release, a failed, stopped or stale dictation.
    var onFreshSpeech: ((String) -> Void)?
    private(set) var destinations: [LiveAgentDestination] = []
    private(set) var selected: LiveAgentDestination?
    private(set) var draft = ""
    private(set) var partial = ""
    private(set) var execute = false

    private let speech: LiveSpeechDriving
    private let transport: any LiveAgentTransport
    private let available: @MainActor () -> Bool
    private var isOpen = false
    private var phase = Phase.idle
    private var sending = false
    /// True once the send task has passed its last check and called the transport.
    private var handedOff = false
    /// A fetch is running and none of its agents is on screen yet.
    private var refreshing = false
    /// A progressive fetch has shown confirmed agents and is still confirming more.
    private var scanning = false
    /// The shown list ended before every listed agent answered (time budget or stop).
    private var incomplete = false
    private var notice: String?
    /// A notice for the next open, after a close interrupted a send.
    private var carried: String?
    private var revision: UInt64 = 0
    private var armed = false
    /// Set by a press, a stop or a send that never left; only an explicit edit,
    /// target or mode change, review(), a successful dictation or a delivered
    /// send (which also empties the draft) clears it, so
    /// an earlier review never comes back on its own.
    private var held = false
    /// The last text, target and mode handed to the transport; identical content is never sent twice.
    private var locked: LiveAgentRequest?
    /// Survives close: only a per-process seeded hash (Hasher) of the text, agent session id and
    /// mode of a request that may have arrived (uncertain, or stopped or closed after hand-off).
    /// Never the text itself, never stored; the next request that leaves replaces it.
    private var possiblyDelivered: Int?
    /// review() on a possibly delivered draft in this open; any edit, target or mode change clears it.
    private var acknowledged = false
    /// Survives close, never leaves memory: a salted hash of every field of the last agent the
    /// person picked by hand in an open and Tend then queued a request for. Nothing else
    /// (no draft, no mode, no outcome) and never a name or pane alone.
    private var lastDelivered: Int?
    /// Random per session object, so per launch; never stored or shown.
    private let identitySalt = UInt64.random(in: .min ... .max)
    /// The agent picked by hand with select() in this open, if any.
    private var chosenByHand: LiveAgentDestination?
    /// Any select() in this open, including choosing none: no preselection may override it.
    private var personChose = false
    /// The fetch generation of this open's first roster; only that answer may preselect.
    private var initialFetch: UInt64?
    /// The current target was preselected from lastDelivered and nobody has picked since.
    private(set) var isPreselected = false
    /// The current target was picked from the explicit pin and nobody has picked since.
    private(set) var isPinned = false
    /// This open already used (or lost) its pinned pick: it is never picked again in this open.
    private var pinSpent = false
    /// The last request of this open that Tend queued under exactly its own receipt
    /// ("dispatch-" + its lowercased dispatch id): only the agent and that id, never text, never
    /// stored. Any open, close, stop, new send, new draft, mode or target change clears it.
    private(set) var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)?
    private var speechGeneration: UInt64 = 0
    private var fetchGeneration: UInt64 = 0
    private var sendGeneration: UInt64 = 0
    private var draftAtPress = ""
    private var fetchTask: Task<Void, Never>?
    private var sendTask: Task<Void, Never>?
    private var armTask: Task<Void, Never>?

    init(speech: LiveSpeechDriving, transport: any LiveAgentTransport, available: @escaping @MainActor () -> Bool) {
        self.speech = speech
        self.transport = transport
        self.available = available
    }

    var isRecording: Bool { phase != .idle }
    var isSending: Bool { sending }
    var canEdit: Bool { isOpen && available() && !sending }
    var canRecord: Bool { canEdit && !isRecording }
    var canRefresh: Bool { canEdit && !refreshing }
    /// The agent list is being read; an empty list then means "not yet", not "none".
    /// Agents already shown during a progressive listing stay usable meanwhile.
    var isLoading: Bool { isOpen && (refreshing || scanning) }

    /// A held, unchanged draft that nothing has handed off may be looked at
    /// again on purpose (review()); never offered for content already handed off.
    /// It is also how a draft that may already have arrived before a close is acknowledged.
    var canReview: Bool {
        guard canEdit, !isRecording, !refreshing, let selected, destinations.contains(selected),
              case .success(let text) = LiveAgentText.check(draft), !isLocked(text, selected) else { return false }
        return held || (isPending(text, selected) && !acknowledged)
    }

    /// Non-nil only while this exact draft, target and mode may be sent and
    /// have been on screen for armDelay; any change yields a new id.
    var approvalID: UInt64? {
        guard armed, !held, canEdit, !isRecording, !refreshing, let selected, destinations.contains(selected),
              case .success(let text) = LiveAgentText.check(draft), !isLocked(text, selected),
              acknowledged || !isPending(text, selected)
        else { return nil }
        return revision
    }

    var status: String {
        if !isOpen { return "에이전트 모드가 닫혀 있어요." }
        if !available() { return "지금은 에이전트에 보낼 수 없어요." }
        switch phase {
        case .preparing: return "받아쓰기를 준비하고 있어요…"
        case .listening: return "듣고 있어요. 다 말했으면 버튼을 놓아 주세요."
        case .finalizing: return "받아쓰고 있어요…"
        case .idle: break
        }
        if sending { return "Tend에 전달하고 있어요…" }
        if let notice { return notice }
        if refreshing { return Self.loading }
        if destinations.isEmpty { return scanning ? Self.loading : incomplete ? Self.noneConfirmed : Self.noAgents }
        // Said while a listing still runs or ended short, so a missing agent is not taken for gone.
        let more = scanning ? " " + Self.stillScanning : incomplete ? " " + Self.partialList : ""
        if let selected, !destinations.contains(selected) { return Self.rechecking + more }
        var pending = false
        let remembered = isPinned ? " " + Self.pinnedHint : isPreselected ? " " + Self.preselectedHint : ""
        switch LiveAgentText.check(draft) {
        case .failure(.empty): return "보낼 내용을 입력하거나 말해 주세요." + remembered + more
        case .failure(.tooLong): return "\(LiveAgentText.limit)자를 넘어서 보낼 수 없어요. 줄여 주세요."
        case .failure(.malformed): return "보낼 수 없는 문자가 있어요. 고쳐 주세요."
        case .failure(.stopWord): return "멈춤 말은 보내지 않아요."
        case .success(let text):
            guard let selected else { return "보낼 에이전트를 골라 주세요." + more }
            if isLocked(text, selected) { return "같은 요청은 다시 보내지 않아요. 고친 뒤 보내 주세요." }
            pending = isPending(text, selected)
        }
        guard let selected else { return "보낼 에이전트를 골라 주세요." + more }
        if pending && !acknowledged {
            return "같은 요청이 앞서 전달됐을 수 있어요. Tend에서 먼저 확인하고, 그래도 보내려면 ‘다시 검토’를 눌러 주세요."
                + remembered
        }
        if held { return "이대로 보내려면 ‘다시 검토’를 누르거나 내용을 고쳐 주세요." + remembered }
        let caution = pending ? " 같은 요청이 이미 전달됐을 수 있으니 Tend에서 먼저 확인해 주세요." : ""
        guard approvalID != nil else { return "내용과 대상을 확인해 주세요…" + remembered + caution + more }
        return "\(selected.displayName)에 \(execute ? "작업 실행" : "질문")으로 보낼 수 있어요." + remembered + caution + more
    }

    /// Said whenever the target came from memory, until the person picks.
    static let preselectedHint = "지난번에 직접 골라 전달한 에이전트라 미리 골라 뒀어요. 맞는지 확인해 주세요."
    /// Said whenever the target came from the explicit pin, until the person picks.
    static let pinnedHint = "기본 에이전트로 정해 둔 곳이라 골라 뒀어요. 맞는지 확인해 주세요."
    /// Said when this open's complete fresh roster has no single agent matching the pin.
    static let pinMissing = "기본 에이전트를 목록에서 찾지 못했어요. 보낼 에이전트를 골라 주세요."

    // MARK: Lifecycle

    func open(draft: String) {
        reset()
        isOpen = true
        self.draft = draft
        notice = carried
        carried = nil
        changed()
        refresh()
        initialFetch = refreshing ? fetchGeneration : nil
    }

    func close() {
        if sending { carried = handedOff ? Self.interrupted : Self.notSent }
        if sending && handedOff, let locked { markPending(locked) }
        reset()
        onChange?()
    }

    /// Ends dictation, a pending fetch and a send in flight; keeps the draft.
    func stop() {
        guard isOpen else { return }
        let wasSending = sending, wasHandedOff = handedOff, wasScanning = scanning
        cancelWork()
        lastQueued = nil
        if wasScanning {
            // What was confirmed stays; a pick this listing had not confirmed again does not.
            incomplete = true
            if let selected, !destinations.contains(selected) {
                self.selected = nil
                isPreselected = false
                isPinned = false
            }
        }
        if wasSending && !wasHandedOff { locked = nil }
        if wasSending && wasHandedOff, let locked { markPending(locked) }
        held = true
        notice = !wasSending ? "멈췄어요." : wasHandedOff ? Self.interrupted : Self.notSent
        changed()
    }

    func refresh() {
        guard canRefresh else { return }
        fetchTask?.cancel()
        fetchGeneration &+= 1
        let current = fetchGeneration
        refreshing = true
        // This refresh replaces any listing still running; its late answers are ignored.
        scanning = false
        incomplete = false
        if notice == Self.fetchFailed || notice == Self.noAgents { notice = nil }
        let transport = transport
        if let progressive = transport as? any LiveAgentProgressiveTransport {
            let update: @Sendable (LiveAgentScan) async -> Void = { [weak self] scan in
                await self?.arrived(scan, current)
            }
            fetchTask = Task { [weak self] in
                guard !Task.isCancelled else { return }
                let result: LiveAgentScan?
                do { result = try await progressive.scan(update) } catch { result = nil }
                self?.fetched(result?.destinations, current, complete: result?.progress == .complete, progressive: true)
            }
        } else {
            fetchTask = Task { [weak self] in
                guard !Task.isCancelled else { return }
                let result: [LiveAgentDestination]?
                do { result = try await transport.destinations() } catch { result = nil }
                self?.fetched(result, current)
            }
        }
        onChange?()
    }

    /// One snapshot of a progressive listing that is still running. Agents in it may be picked
    /// and sent to at once; the draft, mode and latches are never touched. A pick still in it
    /// keeps its approval; a pick this listing showed and then dropped (gone or ambiguous) is
    /// cleared. A pick from before this listing that it has not confirmed yet is only waited
    /// for: approval needs it in the list. Nothing is preselected or forgotten from a snapshot.
    private func arrived(_ scan: LiveAgentScan, _ current: UInt64) {
        guard current == fetchGeneration, isOpen, refreshing || scanning, !Task.isCancelled else { return }
        let had = scanning && selected.map { destinations.contains($0) } == true
        if refreshing, notice == Self.fetchFailed || notice == Self.noAgents { notice = nil }
        refreshing = false
        scanning = true
        var unique: [LiveAgentDestination] = []
        for item in scan.destinations where !unique.contains(item) { unique.append(item) }
        destinations = unique
        let has = selected.map { unique.contains($0) } == true
        if had && !has {
            selected = nil
            isPreselected = false
            isPinned = false
            notice = Self.vanished
            changed()
        } else if has && !had {
            // Confirmed by this listing: approval starts over and needs armDelay again.
            changed()
        } else if offerPin(in: unique, fresh: initialFetch == current) {
            // The pinned agent is confirmed: shown picked at once, approval still needs armDelay.
            changed()
        } else {
            onChange?()
        }
    }

    /// The final roster. `complete` is false when a progressive listing ran out of time first:
    /// such a list is shown, but it neither preselects nor forgets the remembered agent.
    private func fetched(_ result: [LiveAgentDestination]?, _ current: UInt64, complete: Bool = true,
                         progressive: Bool = false) {
        guard current == fetchGeneration, isOpen, !Task.isCancelled else { return }
        // The pick was already confirmed by this same listing: if it stays, so does its approval.
        let had = progressive && scanning && selected.map { destinations.contains($0) } == true
        refreshing = false
        scanning = false
        fetchTask = nil
        let fresh = initialFetch == current
        let first = initialFetch == current && complete
        initialFetch = nil
        guard let result else {
            // An old list may no longer be true; nothing stays selectable.
            destinations = []
            selected = nil
            isPreselected = false
            isPinned = false
            incomplete = false
            notice = Self.fetchFailed
            return changed()
        }
        incomplete = !complete
        if notice == Self.fetchFailed || notice == Self.noAgents { notice = nil }
        var unique: [LiveAgentDestination] = []
        for item in result where !unique.contains(item) { unique.append(item) }
        destinations = unique
        // A pinned pick must still be the one agent the pin matches; once dropped it is not picked again.
        let pinLost = isPinned && pinnedMatch.flatMap { uniqueMatch(in: unique, $0) } != selected
        if let selected, !unique.contains(selected) || pinLost {
            self.selected = nil
            isPreselected = false
            isPinned = false
            notice = Self.vanished
        } else if unique.isEmpty, notice == nil, complete {
            notice = Self.noAgents
        }
        let remembered = rememberedMatch(in: unique)
        // A fresh roster without exactly that agent ends the memory: it is never matched loosely later.
        if complete, lastDelivered != nil, remembered == nil { lastDelivered = nil }
        if let pinnedMatch {
            // The pin replaces the remembered agent while set, even when the pin itself is missing.
            if !offerPin(in: unique, fresh: fresh), fresh, complete, !pinSpent, selected == nil, !personChose,
               notice == nil, uniqueMatch(in: unique, pinnedMatch) == nil {
                notice = Self.pinMissing
            }
        } else if first, let remembered, selected == nil, !personChose, available(), !sending {
            // Only shown, never sent: the mode stays a question, approval still needs armDelay
            // and a deliberate click, and held or pending latches are left as they are.
            selected = remembered
            isPreselected = true
        }
        if had && selected.map({ unique.contains($0) }) == true { onChange?() } else { changed() }
    }

    /// The one roster entry equal in every field to the last hand-picked, queued agent, when
    /// no other entry shares its agent session id or its tmux socket and pane.
    private func rememberedMatch(in roster: [LiveAgentDestination]) -> LiveAgentDestination? {
        guard let lastDelivered else { return nil }
        return uniqueMatch(in: roster) { identityKey($0) == lastDelivered }
    }

    /// The one entry `matches` accepts, when no other entry shares its agent session id or its
    /// tmux socket and pane.
    private func uniqueMatch(in roster: [LiveAgentDestination],
                             _ matches: (LiveAgentDestination) -> Bool) -> LiveAgentDestination? {
        let hits = roster.filter(matches)
        guard hits.count == 1, let hit = hits.first else { return nil }
        let rivals = roster.filter {
            $0 != hit && ($0.agentSessionID == hit.agentSessionID || ($0.socket == hit.socket && $0.pane == hit.pane))
        }
        return rivals.isEmpty ? hit : nil
    }

    /// Shows the pinned agent picked, once per open, from this open's own fresh listing (a running
    /// snapshot or its end) as soon as it confirms exactly one match; never over a pick by hand
    /// (including none), while locked or sending, or again after it was dropped. Only the target
    /// changes: draft, mode and latches stay; approval still needs armDelay and a click.
    private func offerPin(in roster: [LiveAgentDestination], fresh: Bool) -> Bool {
        guard let pinnedMatch, fresh, !pinSpent, selected == nil, !personChose, available(), !sending,
              let hit = uniqueMatch(in: roster, pinnedMatch) else { return false }
        selected = hit
        isPinned = true
        pinSpent = true
        return true
    }

    private func identityKey(_ destination: LiveAgentDestination) -> Int {
        var hasher = Hasher()
        hasher.combine(identitySalt)
        hasher.combine(destination.pane)
        hasher.combine(destination.agentSessionID)
        hasher.combine(destination.kind)
        hasher.combine(destination.project)
        hasher.combine(destination.session)
        hasher.combine(destination.socket)
        return hasher.finalize()
    }

    // MARK: Editing

    func select(_ target: LiveAgentDestination?) {
        guard canEdit, target != selected else { return }
        if let target, !destinations.contains(target) { return }
        // Choosing none over a preselected agent turns the memory down for good.
        if target == nil, isPreselected { lastDelivered = nil }
        selected = target
        chosenByHand = target
        personChose = true
        lastQueued = nil
        isPreselected = false
        isPinned = false
        held = false
        acknowledged = false
        notice = nil
        changed()
    }

    func edit(_ text: String) {
        guard canEdit, text != draft else { return }
        if isRecording {
            cancelSpeech()
            notice = "직접 고쳐서 받아쓰기를 취소했어요."
        } else {
            notice = nil
        }
        draft = text
        held = false
        acknowledged = false
        lastQueued = nil
        changed()
    }

    func setExecute(_ enabled: Bool) {
        guard canEdit, enabled != execute else { return }
        execute = enabled
        held = false
        acknowledged = false
        lastQueued = nil
        notice = nil
        changed()
    }

    /// The person looks at the unchanged draft again on purpose: a new id,
    /// armed after armDelay. Content already handed off stays locked in this
    /// open; after a reopen, review() is the deliberate acknowledgment and the
    /// caution to check Tend first stays on screen.
    func review() {
        guard canReview else { return }
        held = false
        acknowledged = true
        notice = nil
        changed()
    }

    // MARK: Dictation

    func pressBegan() {
        guard canRecord else { return }
        speechGeneration &+= 1
        let current = speechGeneration
        phase = .preparing
        partial = ""
        notice = nil
        held = true
        draftAtPress = draft
        speech.start { [weak self] event in self?.heard(event, current) }
        onChange?()
    }

    func pressEnded() {
        guard phase == .preparing || phase == .listening else { return }
        phase = .finalizing
        speech.finish()
        onChange?()
    }

    private func heard(_ event: LiveSpeechEvent, _ current: UInt64) {
        guard current == speechGeneration, isOpen, isRecording else { return }
        guard available() else {
            cancelSpeech()
            notice = "잠겨서 받아쓰기를 취소했어요."
            return changed()
        }
        switch event {
        case .preparing:
            onChange?()
        case .listening:
            if phase == .preparing { phase = .listening }
            onChange?()
        case .partial(let text):
            partial = LiveText.display(text, limit: 200)
            onChange?()
        case .final(let text):
            // Released on purpose: only pressEnded() moves dictation to finalizing.
            let released = phase == .finalizing
            let startedEmpty = draftAtPress.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            var accepted: String?
            endSpeech()
            if LiveAgentText.isStop(text) {
                notice = "취소했어요. 아무것도 보내지 않았어요."
            } else if draft != draftAtPress {
                notice = "초안이 바뀌어서 받아쓴 말은 넣지 않았어요."
            } else if LiveText.isMalformed(text) {
                notice = "받아쓴 말을 쓸 수 없어요. 직접 입력해 주세요."
            } else {
                let spoken = text.trimmingCharacters(in: .whitespacesAndNewlines)
                // A sentence already handed off (delivered, uncertain or interrupted)
                // is never joined with new speech: the new words start a fresh draft.
                let fresh = isHandedOffText(draft)
                let joined = fresh || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    ? spoken : draft + " " + spoken
                if spoken.isEmpty {
                    notice = "말소리를 듣지 못했어요."
                } else if joined.unicodeScalars.count > LiveAgentText.limit {
                    notice = "\(LiveAgentText.limit)자를 넘어서 받아쓴 말은 넣지 않았어요."
                } else {
                    draft = joined
                    held = false
                    acknowledged = false
                    lastQueued = nil
                    if fresh { notice = "앞 요청은 이미 전달됐을 수 있어요. 새로 말한 문장만 넣었어요." }
                    accepted = joined
                }
            }
            changed()
            if let accepted { announce(accepted, standalone: released && startedEmpty) }
        case .unavailable(let reason):
            endSpeech()
            notice = Self.speechNotice(reason)
            changed()
        }
    }

    /// Reports accepted dictation after changed(). Each callback runs only while nothing has moved
    /// since (same revision, still open, same draft, idle), so a callback that edits, closes or
    /// starts another dictation ends the chain. Never sends and never arms anything.
    private func announce(_ text: String, standalone: Bool) {
        let current = revision
        func still() -> Bool { current == revision && isOpen && draft == text && !isRecording && !sending }
        guard still() else { return }
        onAcceptedSpeech?(text)
        guard standalone, still() else { return }
        onFreshSpeech?(text)
    }

    private static func speechNotice(_ reason: String) -> String {
        switch reason {
        case LiveSpeechReason.microphoneDenied, LiveSpeechReason.microphoneRestricted,
             LiveSpeechReason.microphoneUsageMissing:
            return "마이크를 쓸 수 없어서 받아쓰지 못했어요. 직접 입력해 주세요."
        case LiveSpeechReason.modelUnavailable:
            return "한국어 받아쓰기 모델이 없어요. 직접 입력해 주세요."
        case LiveSpeechReason.noSpeech, LiveSpeechReason.releasedEarly:
            return "말소리를 듣지 못했어요. 버튼을 누른 채로 말해 주세요."
        case LiveSpeechReason.tooLong, LiveSpeechReason.timeout:
            return "너무 길어서 받아쓰지 못했어요. 나눠서 말해 주세요."
        default:
            return "받아쓰지 못했어요. 다시 말하거나 직접 입력해 주세요."
        }
    }

    // MARK: Sending

    func confirm(approvalID id: UInt64) {
        guard let ready = approvalID, ready == id, let destination = selected,
              case .success(let text) = LiveAgentText.check(draft) else { return }
        let request = LiveAgentRequest(destination: destination, text: text, execute: execute, dispatchID: UUID())
        locked = request
        lastQueued = nil
        sending = true
        handedOff = false
        notice = nil
        sendGeneration &+= 1
        let current = sendGeneration
        let transport = transport
        sendTask = Task { [weak self] in
            // Last check on the main actor; a close or stop before this point sends nothing.
            guard self?.handOff(current) == true else { return }
            let delivery = await transport.send(request)
            self?.delivered(delivery, request, current)
        }
        onChange?()
    }

    private func handOff(_ current: UInt64) -> Bool {
        guard current == sendGeneration, sending else { return false }
        // The target must still be in the confirmed list: an agent a listing dropped since the click is not sent to.
        guard !Task.isCancelled, isOpen, available(), let target = locked?.destination, destinations.contains(target) else {
            // Still ours but no longer allowed (for example locked): nothing left.
            sending = false
            sendTask = nil
            locked = nil
            held = true
            notice = Self.notSent
            changed()
            return false
        }
        handedOff = true
        // Another request is leaving: an earlier possibly delivered one is no longer the last word.
        possiblyDelivered = nil
        acknowledged = false
        return true
    }

    private func delivered(_ delivery: LiveAgentDelivery, _ request: LiveAgentRequest, _ current: UInt64) {
        guard current == sendGeneration, sending, isOpen, !Task.isCancelled else { return }
        let destination = request.destination
        sending = false
        handedOff = false
        sendTask = nil
        lastQueued = nil
        switch delivery {
        case .queued(let id):
            // The sent sentence leaves the editor so the next words are a new
            // request; target and mode stay, the lock still refuses a resend.
            draft = ""
            held = false
            // Only a queued request to an agent picked by hand in this open is remembered;
            // sending to a preselected agent leaves the same memory as it was.
            if chosenByHand == destination { lastDelivered = identityKey(destination) }
            // Only Tend's receipt for exactly this dispatch id can be asked about later; any other id
            // is shown as given and never kept, so no answer is looked up for it.
            let exact = id == "dispatch-" + request.dispatchID.uuidString.lowercased()
            if exact { lastQueued = (destination: destination, dispatchID: request.dispatchID) }
            // An exact receipt is named by its own dispatch id (every Tend id starts "dispatch-").
            let receipt = exact ? LiveAgentText.shortReceipt(request.dispatchID) : LiveAgentText.receipt(id)
            notice = "\(destination.displayName)에 전달했어요" + (receipt.isEmpty ? "" : " · 접수 \(receipt)")
                + (exact ? ". 답은 ‘답변 확인’으로 보거나, 창을 열어 두면 도착할 때 볼 수 있어요."
                         : ". 실행 여부와 답은 Tend에서 확인해 주세요.")
        case .uncertain:
            markPending(request)
            notice = "전달됐는지 확인할 수 없어요. 다시 보내기 전에 Tend에서 확인해 주세요."
        case .unavailable:
            locked = nil
            notice = "전달하지 못했어요. 지금은 Tend나 에이전트를 쓸 수 없어요."
        case .changed:
            locked = nil
            if lastDelivered == identityKey(destination) { lastDelivered = nil }
            selected = nil
            isPreselected = false
            isPinned = false
            notice = "에이전트 상태가 바뀌어서 보내지 않았어요. 다시 골라 주세요."
            changed()
            return refresh()
        }
        changed()
    }

    // MARK: State

    private static let interrupted = "보내는 중에 멈췄어요. 이미 전달됐을 수 있으니 Tend에서 확인해 주세요."
    private static let notSent = "보내기 전에 멈췄어요. 아무것도 보내지 않았어요."
    private static let fetchFailed = "에이전트 목록을 불러오지 못했어요. Tend가 켜져 있는지 확인한 뒤 다시 찾기를 눌러 주세요."
    private static let noAgents = "Tend에 연결된 에이전트가 없어요. Tend에서 Codex나 Claude Code를 띄운 뒤 다시 찾기를 눌러 주세요."
    private static let loading = "에이전트 목록을 불러오고 있어요…"
    private static let vanished = "고른 에이전트가 목록에서 사라졌어요. 다시 골라 주세요."
    static let stillScanning = "다른 에이전트는 계속 찾고 있어요."
    static let partialList = "시간 안에 다 확인하지 못해 목록이 일부일 수 있어요. 더 찾으려면 다시 찾기를 눌러 주세요."
    static let noneConfirmed = "시간 안에 확인된 에이전트가 없어요. 다시 찾기를 눌러 주세요."
    static let rechecking = "고른 에이전트를 다시 확인하고 있어요…"

    private func isLocked(_ text: String, _ destination: LiveAgentDestination) -> Bool {
        locked.map { $0.text == text && $0.destination == destination && $0.execute == execute } == true
    }

    private static func pendingKey(_ text: String, _ destination: LiveAgentDestination, _ execute: Bool) -> Int {
        var hasher = Hasher()
        hasher.combine(text)
        hasher.combine(destination.agentSessionID)
        hasher.combine(execute)
        return hasher.finalize()
    }

    private func markPending(_ request: LiveAgentRequest) {
        possiblyDelivered = Self.pendingKey(request.text, request.destination, request.execute)
    }

    /// The draft, target and mode match a request that may already have arrived, even before a close.
    private func isPending(_ text: String, _ destination: LiveAgentDestination) -> Bool {
        possiblyDelivered.map { $0 == Self.pendingKey(text, destination, execute) } == true
    }

    /// The draft is exactly a sentence already handed to the transport, whatever the target or mode now.
    private func isHandedOffText(_ text: String) -> Bool {
        guard let locked, case .success(let checked) = LiveAgentText.check(text) else { return false }
        return checked == locked.text
    }

    /// Any visible change: a new approval id, armed only after armDelay.
    private func changed() {
        revision &+= 1
        armed = false
        armTask?.cancel()
        let current = revision
        armTask = Task { [weak self] in
            try? await Task.sleep(for: Self.armDelay)
            guard let self, !Task.isCancelled, current == self.revision, self.isOpen else { return }
            self.armed = true
            self.onChange?()
        }
        onChange?()
    }

    private func endSpeech() {
        speechGeneration &+= 1
        phase = .idle
        partial = ""
    }

    private func cancelSpeech() {
        guard isRecording else { return }
        endSpeech()
        speech.cancel()
    }

    private func cancelWork() {
        cancelSpeech()
        fetchGeneration &+= 1
        fetchTask?.cancel(); fetchTask = nil
        refreshing = false
        scanning = false
        sendGeneration &+= 1
        sendTask?.cancel(); sendTask = nil
        sending = false
        handedOff = false
    }

    private func reset() {
        cancelWork()
        armTask?.cancel(); armTask = nil
        isOpen = false
        armed = false
        held = false
        acknowledged = false
        revision &+= 1
        locked = nil
        destinations = []
        incomplete = false
        selected = nil
        chosenByHand = nil
        personChose = false
        initialFetch = nil
        isPreselected = false
        isPinned = false
        pinSpent = false
        lastQueued = nil
        draft = ""
        execute = false
        notice = nil
    }
}
