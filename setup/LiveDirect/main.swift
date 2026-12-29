import AppKit

final class CommandPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { (delegate as? DirectPanel)?.stop() }
}

@MainActor final class DirectPanel: NSObject, NSWindowDelegate, NSTextFieldDelegate, DirectPanelEvents {
    let panel = CommandPanel(contentRect: NSRect(x: 0, y: 0, width: 450, height: 250),
                             styleMask: [.titled, .closable, .nonactivatingPanel], backing: .buffered, defer: false)
    private let field = NSTextField()
    private let status = NSTextField(wrappingLabelWithString: "")
    private let approve = NSButton(title: "확인 후 실행", target: nil, action: #selector(confirm))
    private let voice = NSButton(title: "말하기", target: nil, action: #selector(dictate))
    private let speech = LiveSpeech()
    private let ring = LiveOverlay()
    private var session = DirectSession<DirectAX>()
    private var worker: Task<Void, Never>?
    private var card: (UInt64, DirectCommand, pid_t)?
    private var recording = false
    private var revision = 0
    private var now: TimeInterval { ProcessInfo.processInfo.systemUptime }

    func show() {
        panel.title = "Haejo Live · 직접 실행 시험판"
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        field.placeholderString = "다음 버튼 눌러 줘   /   메모에 “오후 3시” 써 줘"
        field.setAccessibilityLabel("실행할 명령")
        field.delegate = self
        field.cell?.sendsActionOnEndEditing = false
        field.target = self
        field.action = #selector(submit)
        let lookup = NSButton(title: "대상 찾기", target: self, action: #selector(search))
        let cancel = NSButton(title: "중단", target: self, action: #selector(stop))
        cancel.keyEquivalent = "\u{1b}"
        approve.target = self
        voice.target = self
        let buttons = NSStackView(views: [voice, lookup, cancel, approve])
        buttons.distribution = .equalSpacing
        status.maximumNumberOfLines = 0
        let stack = NSStackView(views: [field, status, buttons])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.distribution = .equalSpacing
        stack.frame = panel.contentView!.bounds.insetBy(dx: 18, dy: 16)
        for view in stack.arrangedSubviews {
            view.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }
        if DirectOptions.current.enabled {
            status.preferredMaxLayoutWidth = stack.frame.width
            status.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            stack.widthAnchor.constraint(equalToConstant: stack.frame.width).isActive = true
        }
        panel.contentView!.addSubview(stack)
        panel.center()
        panel.orderFrontRegardless()
        reset("대상 앱을 앞에 두세요. 클릭과 입력은 확인을 눌러야 실행됩니다.")
    }

    private func tell(_ message: String, announce: Bool = true) {
        status.stringValue = message
        status.setAccessibilityValue(message)
        DirectTrace(id: session.generation, phase: "status").log("revision=\(revision) value_changed")
        NSAccessibility.post(element: status, notification: .valueChanged)
        guard announce else { return }
        NSAccessibility.post(element: panel, notification: .announcementRequested,
            userInfo: [.announcement: message, .priority: NSAccessibilityPriorityLevel.high.rawValue])
    }

    private func reset(_ message: String) {
        revision += 1
        worker?.cancel()
        worker = nil
        session.stop()
        card = nil
        ring.clear()
        speech.cancel()
        recording = false
        voice.title = "말하기"
        approve.isEnabled = false
        tell(session.notice(message))
    }

    func windowWillClose(_ notification: Notification) { stop(); NSApp.terminate(nil) }
    func controlTextDidChange(_ notification: Notification) {
        if let notice = session.interruptionNotice { reset(notice) }
        else if card != nil || worker != nil || recording { reset("명령이 바뀌어 이전 작업을 취소했습니다.") }
    }
    @objc func stop() {
        DirectTrace(id: session.generation, phase: "stop").log("released=\(session.releasedForExecution)")
        field.stringValue = ""
        reset(session.releasedForExecution ? "이미 보낸 요청은 취소되지 않습니다. 대상 화면을 확인하세요." : "중단했습니다.")
    }

    var interruptionNotice: String? { session.interruptionNotice }
    func interrupt(_ notice: String) { reset(notice) }
    @objc private func submit() { route(.submit) }
    @objc private func search() { route(.lookup) }
    @objc private func dictate() { route(.dictate) }

    func startDictation() {
        if recording { speech.finish(); voice.title = "인식 중"; return }
        reset("음성 인식 준비 중 · 입력 내용에는 따옴표가 필요합니다.")
        recording = true
        voice.title = "말하기 종료"
        let version = revision
        speech.start { [weak self] event in
            guard let self, self.revision == version else { return }
            switch event {
            case .preparing: break
            case .listening: self.tell("듣고 있습니다.")
            case .partial(let text):
                if DirectCommand.request(text, enabled: DirectOptions.current.enabled) == .stop { self.stop() }
            case .final(let text):
                self.field.stringValue = text
                // The active field editor may still contain the previous command.
                if DirectOptions.current.enabled { self.startSearch(text) }
                else { self.search() }
            case .unavailable: self.reset("음성 인식을 사용할 수 없습니다. 명령을 입력하세요.")
            }
        }
    }

    func startSearch() {
        startSearch(field.currentEditor()?.string ?? field.stringValue)
    }

    private func startSearch(_ text: String) {
        reset("대상을 찾고 있습니다.")
        guard let command = DirectCommand.request(text, enabled: DirectOptions.current.enabled) else {
            DirectTrace(id: session.generation, phase: "intent").log("rejected")
            tell("명령을 확인하세요. 입력할 내용은 따옴표로 감싸세요."); return
        }
        guard let id = session.begin(command) else { stop(); return }
        DirectTrace(id: id, phase: "intent").log("parsed")
        guard AXIsProcessTrusted() else { reset("시험 앱의 손쉬운 사용 권한이 필요합니다."); return }
        guard let app = NSWorkspace.shared.frontmostApplication, let bundle = app.bundleIdentifier,
              app.processIdentifier != getpid(), ["com.apple.Safari", "com.apple.TextEdit"].contains(bundle)
        else { reset("시험판은 Safari와 텍스트 편집기만 지원합니다."); return }
        lookup(command, pid: app.processIdentifier, id: id, preview: bundle)
    }

    @objc private func confirm() {
        guard approve.isEnabled, let (id, command, pid) = card else { return }
        approve.isEnabled = false
        // Updating status or double-clicking must not re-arm this card.
        card = nil
        ring.clear()
        let baseline: AXUIElement?
        if case .fill = command {
            guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
                  let active = try? DirectAX.activeElement(pid: pid) else {
                reset(DirectFault.focus.instruction)
                return
            }
            baseline = active
        } else { baseline = nil }
        tell("승인한 대상과 화면을 다시 확인하고 있습니다.")
        let version = revision
        let trace = DirectTrace(id: id, phase: "approval")
        worker = Task {
            do {
                let step = try await DirectApproval.run(
                    id: id, command: command, baseline: baseline,
                    session: { self.session }, now: { self.now },
                    scan: { refocused in
                        let result = try await self.scan(command, pid: pid, id: id, version: version,
                                                         phase: refocused ? "refocus" : "approval")
                        guard result.0.needsScroll else { return result }
                        guard !self.session.scrollRequested, !refocused else { throw DirectFault.occluded }
                        try await DirectReveal.run(enabled: DirectOptions.current.enabled,
                            target: result.0, finished: result.1, command: command, id: id,
                            session: { self.session }, now: { self.now },
                            foreground: { self.revision == version && NSWorkspace.shared.frontmostApplication?.processIdentifier == pid },
                            scroll: { target in
                                if let baseline, try DirectAX.activeElement(pid: pid) != baseline { throw DirectFault.focusMoved }
                                self.session.markScrollRequest()
                                try target.reveal()
                                trace.log("scroll_requested")
                            }, rescan: {
                                let next = try await self.scan(command, pid: pid, id: id, version: version, phase: "after_scroll")
                                let a = result.0.anchor, b = next.0.anchor
                                trace.log("scroll_width_delta=\(next.0.width - result.0.width) scroll_height_delta=\(next.0.height - result.0.height) anchor_changed=\(a != b)")
                                return next
                            }, newCard: { fresh in
                                guard let bundle = NSRunningApplication(processIdentifier: pid)?.bundleIdentifier
                                else { throw DirectFault.window }
                                let next = try self.session.afterScroll(fresh, id: id, now: self.now)
                                self.revision += 1
                                self.worker = nil
                                trace.log("scroll_reconfirm")
                                self.showCard(fresh, command: command, id: next, preview: bundle)
                            })
                        // End this task. Only the next explicit gesture may execute.
                        throw DirectFault.cancelled
                    },
                    previous: { $0.previous }, identity: { $0.element },
                    currentFocus: {
                        let active = try DirectAX.activeElement(pid: pid)
                        trace.log("focus_token=\(CFHash(active))")
                        return active
                    },
                    foreground: { self.revision == version && NSWorkspace.shared.frontmostApplication?.processIdentifier == pid },
                    difference: { $0.difference(from: $1) },
                    requestFocus: { target in
                        self.session.markFocusRequest()
                        let result = target.requestFocus()
                        trace.log("focus_request=\(result.rawValue)")
                        if result == .cannotComplete { throw DirectFault.focusUncertain }
                        guard result == .success else { throw DirectFault.focus }
                    },
                    dispatch: { target in
                        guard let action = self.session.approve(target, id: id, now: self.now) else {
                            throw DirectFault.expired
                        }
                        let result = target.perform(action)
                        trace.log("dispatch=\(result.rawValue)")
                        self.field.stringValue = ""
                        guard result == .success else {
                            self.reset("실행 결과가 불확실합니다. 재시도 전 대상 화면을 확인하세요.")
                            return
                        }
                        if case .fill(_, let value) = action {
                            self.verify(target, value: value, trace: trace)
                        } else {
                            self.verifyClick(target, command: action, trace: trace)
                        }
                    })
                if step == .unchanged && revision == version {
                    trace.log("unchanged_no_write")
                    reset("이미 같은 내용입니다. 다시 입력하지 않았습니다.")
                }
            } catch { refuse(error, trace: trace, version: version) }
        }
    }

    private func refuse(_ error: Error, trace: DirectTrace, version: Int) {
        guard revision == version else { return }
        let reason = error as? DirectFault ?? .cancelled
        trace.log("refused=\(reason)")
        reset(reason.instruction)
    }

    private func scan(_ command: DirectCommand, pid: pid_t, id: UInt64, version: Int,
                      phase: String) async throws -> (DirectAX, TimeInterval) {
        let trace = DirectTrace(id: id, phase: phase)
        trace.log("start")
        try await Task.sleep(for: .milliseconds(60))
        guard revision == version else { throw DirectFault.cancelled }
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { throw DirectFault.foreground }
        let read = Task.detached(priority: .userInitiated) {
            let target = try DirectAX.find(command, pid: pid, trace: trace)
            return (target, ProcessInfo.processInfo.systemUptime)
        }
        let (target, finished) = try await withTaskCancellationHandler {
            try await read.value
        } onCancel: { read.cancel() }
        guard revision == version else { throw DirectFault.cancelled }
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { throw DirectFault.foreground }
        trace.log("target=\(target.token) age_ms=\(Int((now - finished) * 1000))")
        return (target, finished)
    }

    private func lookup(_ command: DirectCommand, pid: pid_t, id: UInt64, preview: String) {
        let version = revision
        let trace = DirectTrace(id: id, phase: "lookup")
        worker = Task {
            do {
                var anchor: DirectAX?
                while true {
                    let (target, finished) = try await scan(command, pid: pid, id: id, version: version, phase: "lookup")
                    guard revision == version else { return }
                    if let anchor, anchor != target { throw DirectFault.changed }
                    if now - finished < 0.03 {
                        worker = nil
                        showCard(target, command: command, id: id, preview: preview)
                        return
                    }
                    guard anchor == nil else { throw DirectFault.stale }
                    anchor = target
                    trace.log("stale_rescan")
                }
            } catch { refuse(error, trace: trace, version: version) }
        }
    }

    private func verifyClick(_ target: DirectAX, command: DirectCommand, trace: DirectTrace) {
        let enabled = DirectOptions.current.enabled
        let unknown = DirectClick.unverified.message(enabled: enabled)
        let checkingText: Bool
        if case .pressAndCheck = command { checkingText = true } else { checkingText = false }
        guard enabled, target.role == "AXButton", checkingText || target.expanded != nil else {
            trace.log("click_result=unverified")
            reset(unknown)
            return
        }
        let version = revision
        session.beginVerification()
        tell(checkingText ? "클릭 요청을 보냈습니다. 요청한 문구가 나타났는지 확인 중입니다." :
            "클릭 요청을 보냈습니다. 버튼 상태를 확인 중입니다.")
        worker = Task {
            let start = ContinuousClock.now
            var elapsed = Duration.zero
            var samples = [DirectAX]()
            for index in 0..<2 {
                if checkingText && index == 1 {
                    let deadline = start.advanced(by: DirectTextEvidence<AXUIElement>.observationWindow)
                    do { try await Task.sleep(until: deadline, clock: .continuous) }
                    catch { return }
                }
                elapsed = start.duration(to: .now)
                guard revision == version, !Task.isCancelled else { return }
                guard let (fresh, finished) = try? await scan(command, pid: target.pid, id: trace.id,
                                                              version: version, phase: "click_readback"),
                      now - finished < 0.03 else { break }
                samples.append(fresh)
            }
            guard revision == version, !Task.isCancelled else { return }
            if checkingText {
                let observed = DirectTextEvidence<AXUIElement>.confirmed(
                    before: target.evidence, elapsed: elapsed, samples: samples.map { ($0, $0.evidence) },
                    sameTarget: target.sameClickTarget)
                trace.log(observed ? "click_result=text_observed" : "click_result=unverified")
                reset(observed ? "같은 화면에서 요청한 문구가 새로 나타난 것을 확인했습니다." : unknown)
                return
            }
            let outcome = DirectClick.outcome(before: target.expanded, samples: samples.map(target.expansionSample))
            trace.log("click_result=\(outcome.rawValue)")
            reset(outcome.message(enabled: enabled))
        }
    }

    private func showProgress(_ progress: DirectReadback.Progress, pid: pid_t) {
        guard !Task.isCancelled, progress.isCurrent(revision: revision, checkingResult: session.checkingResult),
              NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { return }
        // Do not queue an interim high-priority announcement behind a later stop.
        tell("입력값이 일치했습니다. 변경이 유지되는지 확인 중입니다.", announce: false)
    }

    private func verify(_ target: DirectAX, value: String, trace: DirectTrace) {
        let version = revision
        let enabled = DirectOptions.current.enabled
        session.beginVerification()
        let started = now
        tell("입력한 값을 확인하고 있습니다.")
        worker = Task {
            let check = Task.detached {
                var readback = DirectReadback(requireStableTail: enabled)
                for index in DirectReadback.delays.indices {
                    try Task.checkCancellation()
                    let elapsed = Int((ProcessInfo.processInfo.systemUptime - started) * 1000)
                    let delay = DirectReadback.waitMilliseconds(index: index, elapsed: elapsed, enabled: enabled)
                    try await Task.sleep(for: .milliseconds(delay))
                    let exact = try target.verifyValue(value)
                    let observed = Int((ProcessInfo.processInfo.systemUptime - started) * 1000)
                    trace.log("readback=\(exact) sample=\(index) elapsed_ms=\(observed)")
                    if readback.observe(exact) { return true }
                    if let progress = readback.takeProgress(revision: version) {
                        await self.showProgress(progress, pid: target.pid)
                    }
                }
                return readback.confirmedAtEnd
            }
            let verified = await withTaskCancellationHandler {
                (try? await check.value) == true
            } onCancel: { check.cancel() }
            guard revision == version, !Task.isCancelled else { return }
            let ok = verified && NSWorkspace.shared.frontmostApplication?.processIdentifier == target.pid
            trace.log("verified=\(ok)")
            reset(ok ? "입력란에서 요청한 값을 확인했습니다." :
                    "입력 요청을 보냈지만 결과를 확인할 수 없습니다. 다시 입력하기 전에 대상 값을 확인하세요.")
        }
    }

    private func showCard(_ target: DirectAX, command: DirectCommand, id: UInt64, preview: String) {
        let version = revision
        let pid = target.pid
        func caption(_ name: String) -> String {
            var parts = [name]
            // AXIdentifier is internal. Leave it out of the visible card.
            for (index, label) in target.labels.enumerated()
                where index != 4 && !label.isEmpty && !parts.contains(label) {
                parts.append(label)
            }
            return parts.joined(separator: " / ")
        }
        let detail: String
        switch command {
        case .stop: return
        case .press(let name), .pressAndCheck(let name, _):
            if target.labels.contains(where: DirectCommand.requiresDocument), target.document?.isEmpty != false {
                reset("이 창에서는 전송·결제·삭제 대상을 확인할 수 없습니다."); return
            }
            let role = target.role == "AXLink" ? "링크" : "버튼"
            var resultCheck = ""
            if case .pressAndCheck(_, let expected) = command {
                guard target.evidence == nil else {
                    reset("요청한 문구가 이미 있습니다. 클릭하지 않았습니다. 화면을 확인하세요.")
                    return
                }
                resultCheck = "\n클릭 뒤 확인할 문구 “\(expected)”"
            }
            detail = target.needsScroll ? "‘\(caption(name))’ \(role) · 이번 승인은 스크롤만 합니다."
                : "‘\(caption(name))’ \(role) 클릭 · 전송이나 결제가 바로 진행될 수 있습니다." + resultCheck
        case .fill(let name, let value):
            let role = target.role == "AXTextArea" ? "텍스트 영역" : "입력란"
            detail = "‘\(caption(name))’ \(role) \(target.previous?.isEmpty == false ? "기존 내용을 덮어씁니다" : "입력")\n“\(value)”"
        }
        let host = target.document.flatMap { URL(string: $0)?.host }.map { " · " + $0 } ?? ""
        approve.title = target.needsScroll ? "스크롤만 허용" : "확인 후 실행"
        let condition: String
        if target.needsScroll {
            condition = "화면 밖 또는 가려짐 · 스크롤 후 다시 승인"
        } else if session.scrollRequested {
            condition = "스크롤 완료 · 강조한 대상을 확인한 뒤 승인하세요"
        } else {
            condition = DirectOptions.current.enabled ? "30초 이내 확인 · 스크롤 시 다시 승인" : "30초 이내 확인"
        }
        let message = "\(preview)\(host) · \(target.title)\n\(condition)\n\(detail)"
        status.stringValue = message
        guard status.cell!.cellSize(forBounds: NSRect(x: 0, y: 0, width: 410, height: 2000)).height < 130,
              session.stage(target, id: id, now: now) else { reset("확인 문구가 너무 깁니다."); return }
        DirectTrace(id: id, phase: "card").log("target=\(target.token) window=\(target.windowID)")
        card = (id, command, pid)
        tell(message)
        if !target.needsScroll {
            ring.show(windowID: target.windowID, pid: pid, windowFrame: target.windowFrame, targetFrame: target.frame)
        }
        Task {
            try? await Task.sleep(nanoseconds: 650_000_000)
            guard revision == version, card?.0 == id else { return }
            approve.isEnabled = true
            try? await Task.sleep(nanoseconds: 29_350_000_000)
            if revision == version && !session.checkingResult { reset("확인 시간이 지났습니다.") }
        }
    }
}

let app = NSApplication.shared
let direct = DirectPanel()
direct.show()
app.run()
