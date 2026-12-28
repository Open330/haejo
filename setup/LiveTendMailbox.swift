import Darwin
import Foundation

// Delivers one reviewed Live agent draft to one Tend agent over Tend's local
// IPC socket, as Tend's desktop operator console (origin.console), never as an
// agent. Called only from the single reviewed send click. Three fresh
// connections, one JSON line each: hello, collaboration_context,
// collaboration_send. No processes, environment, files, logs or retries; only
// the reviewed sentence leaves this file. Anything unclear after the send
// line may have gone out is .uncertain; a definite refusal before it is
// .unavailable or .changed.
//
// preview(pane:socket:) is the read-only recipient check for the picker: one
// collaboration_context line on one fresh connection, no hello, no draft, no
// retries. It returns only a primary codex/claude_code agent that Tend resolves
// to exactly that pane and socket.
//
// answer(for:dispatchID:) is the read-only look at the one request this
// console sent, made only when the person asks: one collaboration_peek line on
// one fresh connection, no hello, no ack, no claim, no retries. It returns only
// that request's status and, once Tend records a matching terminal reply, the
// reply body cleaned for display. Nothing else from Tend is passed on.
// waitAnswer(for:dispatchID:) is the same look as one collaboration_wait line,
// which Tend holds until that request ends or answerWaitSeconds pass.

struct LiveTendMailbox: Sendable {
    static let protocolVersion = 6
    static let capabilities: Set<String> = ["collaboration_dispatch_v1", "collaboration_user_authorized_v2"]
    static let responseLimit = 64 * 1024
    /// Characters (grapheme clusters) of a reply body shown; longer ones end in answerMarker.
    static let answerLimit = 4000
    static let answerMarker = "…"
    /// Seconds Tend may hold one collaboration_wait line; under the 3 s step bound.
    static let answerWaitSeconds = 2

    private let path: String
    private let available: @Sendable () -> Bool
    private let stepMilliseconds: Int
    private let callNanoseconds: UInt64

    init() {
        self.init(path: "/tmp/tend-\(getuid()).sock", available: { DesktopSession.current() == .available })
    }

    /// Tests point this at a temporary fake socket.
    init(path: String, available: @escaping @Sendable () -> Bool,
         stepMilliseconds: Int = 3000, callMilliseconds: Int = 10000) {
        self.path = path
        self.available = available
        self.stepMilliseconds = max(1, stepMilliseconds)
        self.callNanoseconds = UInt64(max(1, callMilliseconds)) * 1_000_000
    }

    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery {
        let target = request.destination
        guard Self.wellFormed(target) else { return .changed }
        guard Self.reviewed(request.text), !Task.isCancelled, available() else { return .unavailable }
        let deadline = DispatchTime.now().uptimeNanoseconds &+ callNanoseconds
        let origin = Origin(pane: target.pane, socket: target.socket, console: true)
        let selector = "session:" + target.agentSessionID
        let id = request.dispatchID.uuidString.lowercased()

        let hello: HelloReply? = await exchange(Envelope(kind: "hello", client: "haejo-live"), deadline)
        guard hello?.supported == true, !Task.isCancelled else { return .unavailable }

        let context: ContextReply? = await exchange(
            Envelope(kind: "collaboration_context", origin: origin, previewTarget: selector), deadline)
        guard let context, context.ok == true, context.`protocol` == Self.protocolVersion else { return .unavailable }
        guard context.resolvedRecipient?.eligible(for: target) == true else { return .changed }

        let dispatch = Dispatch(dispatchId: id, kind: request.execute ? "task" : "question",
                                workMode: request.execute ? "execute" : "read_only", body: request.text,
                                paths: [], expectsReply: true, userAuthorized: true)
        guard Self.reviewed(request.text), !Task.isCancelled,
              let line = Self.line(Envelope(kind: "collaboration_send", origin: origin, target: selector,
                                            view: "metadata", request: dispatch))
        else { return .unavailable }
        let path = self.path, step = stepMilliseconds
        guard let fd = await Self.io({ Wire.connect(path, deadline, step) }) else { return .unavailable }
        guard !Task.isCancelled, available() else { Darwin.close(fd); return .unavailable }
        // The only write of the draft; from here on nothing is definite.
        let reply = await Self.io { () -> Data? in
            defer { Darwin.close(fd) }
            guard Wire.write(fd, line, deadline, step) else { return nil }
            return Wire.read(fd, deadline, step)
        }
        guard let reply, let receipt = try? Self.decoder.decode(Receipt.self, from: reply),
              receipt.confirms(id, target) else { return .uncertain }
        return .queued("dispatch-" + id)
    }

    /// The eligible primary agent Tend resolves to exactly this pane and socket, or nil.
    func preview(pane: String, socket: String) async -> LiveAgentDestination? {
        guard Self.paneShaped(pane), Self.safe(socket), !Task.isCancelled, available() else { return nil }
        let deadline = DispatchTime.now().uptimeNanoseconds &+ callNanoseconds
        let origin = Origin(pane: pane, socket: socket, console: true)
        let context: ContextReply? = await exchange(
            Envelope(kind: "collaboration_context", origin: origin, previewTarget: pane), deadline)
        guard let context, context.ok == true, context.`protocol` == Self.protocolVersion,
              let recipient = context.resolvedRecipient, recipient.pane == pane, recipient.socket == socket,
              let found = recipient.destination, Self.wellFormed(found), recipient.eligible(for: found),
              !Task.isCancelled else { return nil }
        return found
    }

    /// The status of the request this console sent as dispatchID to target and,
    /// when finished, the cleaned reply body; nil for anything unclear.
    func answer(for target: LiveAgentDestination, dispatchID: UUID) async -> (state: String, body: String)? {
        guard Self.wellFormed(target), !Task.isCancelled, available() else { return nil }
        let deadline = DispatchTime.now().uptimeNanoseconds &+ callNanoseconds
        let origin = Origin(pane: target.pane, socket: target.socket, console: true)
        let id = dispatchID.uuidString.lowercased()
        let peek: Peek? = await exchange(
            Envelope(kind: "collaboration_peek", origin: origin, view: "full", requestId: "dispatch-" + id), deadline)
        guard let peek, !Task.isCancelled, let found = peek.answer(id, target) else { return nil }
        return found
    }

    /// The same look as answer(for:dispatchID:), but Tend holds the one line
    /// until that request reaches a terminal state or answerWaitSeconds pass,
    /// then replies with the same collaboration_request; one collaboration_wait
    /// line on one fresh connection, no hello, no ack, no claim, no second try.
    /// The same guard and the same exact check as answer; nil for anything unclear.
    func waitAnswer(for target: LiveAgentDestination, dispatchID: UUID) async -> (state: String, body: String)? {
        guard Self.wellFormed(target), !Task.isCancelled, available() else { return nil }
        let deadline = DispatchTime.now().uptimeNanoseconds &+ callNanoseconds
        let origin = Origin(pane: target.pane, socket: target.socket, console: true)
        let id = dispatchID.uuidString.lowercased()
        let peek: Peek? = await exchange(
            Envelope(kind: "collaboration_wait", origin: origin, view: "full", requestId: "dispatch-" + id,
                     timeoutSecs: Self.answerWaitSeconds), deadline)
        guard let peek, !Task.isCancelled, let found = peek.answer(id, target) else { return nil }
        return found
    }

    // MARK: Checks

    private static func reviewed(_ text: String) -> Bool {
        if case .success(let checked) = LiveAgentText.check(text) { return checked == text }
        return false
    }

    private static func wellFormed(_ target: LiveAgentDestination) -> Bool {
        paneShaped(target.pane) && UUID(uuidString: target.agentSessionID) != nil
            && ["codex", "claude_code"].contains(target.kind)
            && [target.project, target.session, target.socket].allSatisfy { safe($0) }
    }

    /// "%" then 1-9 ASCII digits.
    private static func paneShaped(_ pane: String) -> Bool {
        let digits = pane.dropFirst()
        return pane.first == "%" && (1...9).contains(digits.count) && digits.allSatisfy { $0.isASCII && $0.isNumber }
    }

    /// Nonempty, bounded, one line: no control characters (not even tab or newline) or malformed text.
    private static func safe(_ value: String) -> Bool {
        !value.isEmpty && value.utf8.count <= 4096 && !LiveText.isMalformed(value)
            && !value.unicodeScalars.contains { $0.value < 0x20 || $0.value == 0x7F }
    }

    // MARK: Messages

    private struct Origin: Encodable { let pane: String; let socket: String; let console: Bool }

    private struct Dispatch: Encodable {
        let dispatchId: String, kind: String, workMode: String, body: String
        let paths: [String], expectsReply: Bool, userAuthorized: Bool
    }

    private struct Envelope: Encodable {
        let `protocol` = LiveTendMailbox.protocolVersion
        let kind: String
        var client: String?
        var origin: Origin?
        var previewTarget: String?
        var target: String?
        var view: String?
        var request: Dispatch?
        var requestId: String?
        var timeoutSecs: Int?
    }

    private struct HelloReply: Decodable {
        let ok: Bool?, `protocol`: Int?, minProtocol: Int?, maxProtocol: Int?, capabilities: [String]?

        var supported: Bool {
            let version = LiveTendMailbox.protocolVersion
            return ok == true && `protocol` == version && (minProtocol ?? .max) <= version
                && (maxProtocol ?? .min) >= version
                && LiveTendMailbox.capabilities.isSubset(of: capabilities ?? [])
        }
    }

    private struct Recipient: Decodable {
        let pane: String?, agentSessionId: String?, agentKind: String?, cwd: String?
        let tmuxSessionName: String?, socket: String?, draining: Bool?, state: String?, launchPurpose: String?

        /// All six fields present and equal to the approved target; a primary agent, not draining, idle or working.
        func eligible(for target: LiveAgentDestination) -> Bool {
            cwd == target.project && tmuxSessionName == target.session && draining == false
                && launchPurpose == "primary" && (state == "idle" || state == "working") && names(target)
        }

        /// The six fields as a destination when all are present; the caller checks them.
        var destination: LiveAgentDestination? {
            guard let pane, let agentSessionId, let agentKind, let cwd, let tmuxSessionName, let socket else { return nil }
            return LiveAgentDestination(pane: pane, agentSessionID: agentSessionId, kind: agentKind, project: cwd,
                                        session: tmuxSessionName, socket: socket)
        }

        /// The receipt's recipient: identity present and equal; anything else given must agree too.
        func names(_ target: LiveAgentDestination) -> Bool {
            pane == target.pane && agentSessionId == target.agentSessionID && agentKind == target.kind
                && socket == target.socket && (cwd ?? target.project) == target.project
                && (tmuxSessionName ?? target.session) == target.session
        }
    }

    private struct ContextReply: Decodable {
        let ok: Bool?, `protocol`: Int?, resolvedRecipient: Recipient?
    }

    private struct Receipt: Decodable {
        struct Request: Decodable {
            let id: String?, dispatchId: String?, to: Recipient?, status: String?, expectsReply: Bool?
        }
        let ok: Bool?, `protocol`: Int?, collaborationRequest: Request?

        func confirms(_ id: String, _ target: LiveAgentDestination) -> Bool {
            guard ok == true, `protocol` == LiveTendMailbox.protocolVersion, let request = collaborationRequest,
                  let to = request.to else { return false }
            return request.id == "dispatch-" + id && request.dispatchId == id && request.expectsReply == true
                && ["queued", "claimed", "completed"].contains(request.status ?? "") && to.names(target)
        }
    }

    private struct Peek: Decodable {
        struct Sender: Decodable { let console: Bool? }
        struct Reply: Decodable { let status: String?, body: String? }
        struct Request: Decodable {
            let id: String?, dispatchId: String?, to: Recipient?, from: Sender?, status: String?
            let userAuthorized: Bool?, expectsReply: Bool?, reply: Reply?
        }
        let ok: Bool?, `protocol`: Int?, collaborationRequest: Request?

        /// Only the exact request this console sent to target, with a reply that agrees with its status.
        func answer(_ id: String, _ target: LiveAgentDestination) -> (state: String, body: String)? {
            guard ok == true, `protocol` == LiveTendMailbox.protocolVersion, let request = collaborationRequest,
                  request.id == "dispatch-" + id, request.dispatchId == id, request.to?.names(target) == true,
                  request.from?.console == true, request.userAuthorized == true, request.expectsReply == true,
                  let status = request.status else { return nil }
            switch status {
            case "queued", "claimed":
                guard request.reply == nil else { return nil }
                return (state: status, body: "")
            case "completed", "blocked", "declined", "failed":
                guard let reply = request.reply, reply.status == status, let body = reply.body else { return nil }
                return (state: status, body: LiveTendMailbox.shown(body))
            case "expired", "cancelled":
                guard let reply = request.reply else { return (state: status, body: "") }
                guard reply.status == status else { return nil }
                return (state: status, body: LiveTendMailbox.shown(reply.body ?? ""))
            default:
                return nil
            }
        }
    }

    /// A reply body for display: line breaks kept as LF, tabs as spaces; other
    /// control, bidi/format (except joiners inside emoji and scripts),
    /// private-use and unassigned scalars dropped; trimmed; at most answerLimit
    /// whole characters, then answerMarker.
    private static func shown(_ body: String) -> String {
        var scalars = String.UnicodeScalarView()
        var afterCR = false
        for scalar in body.unicodeScalars {
            let wasCR = afterCR
            afterCR = scalar == "\r"
            switch scalar {
            case "\n": if !wasCR { scalars.append("\n") }; continue
            case "\r", "\u{2028}", "\u{2029}", "\u{85}": scalars.append("\n"); continue
            case "\t": scalars.append(" "); continue
            case "\u{200C}", "\u{200D}": scalars.append(scalar); continue
            default: break
            }
            if CharacterSet.controlCharacters.contains(scalar) { continue }
            switch scalar.properties.generalCategory {
            case .format, .privateUse, .surrogate, .unassigned, .lineSeparator, .paragraphSeparator: continue
            default: scalars.append(scalar)
            }
        }
        let text = String(scalars).trimmingCharacters(in: .whitespacesAndNewlines)
        guard text.count > answerLimit else { return text }
        return String(text.prefix(answerLimit)) + answerMarker
    }

    private static var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private static func line(_ message: Envelope) -> [UInt8]? {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        guard let data = try? encoder.encode(message) else { return nil }
        return Array(data) + [10]
    }

    /// One request on a fresh connection; nil on any failure.
    private func exchange<Reply: Decodable>(_ message: Envelope, _ deadline: UInt64) async -> Reply? {
        guard let line = Self.line(message) else { return nil }
        let path = self.path, step = stepMilliseconds
        let reply = await Self.io { () -> Data? in
            guard let fd = Wire.connect(path, deadline, step) else { return nil }
            defer { Darwin.close(fd) }
            guard Wire.write(fd, line, deadline, step) else { return nil }
            return Wire.read(fd, deadline, step)
        }
        return reply.flatMap { try? Self.decoder.decode(Reply.self, from: $0) }
    }

    /// Blocking socket calls run off the caller's executor, bounded by the deadlines.
    private static func io<T: Sendable>(_ work: @escaping @Sendable () -> T) async -> T {
        await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async { continuation.resume(returning: work()) }
        }
    }
}

// MARK: Socket

private enum Wire {
    /// Milliseconds left for one wait: the step bound, cut by the whole-call deadline.
    private static func wait(_ fd: Int32, _ events: Int32, _ deadline: UInt64, _ step: Int) -> Bool {
        while true {
            let now = DispatchTime.now().uptimeNanoseconds
            guard now < deadline else { return false }
            let left = Int32(min(UInt64(step), (deadline - now) / 1_000_000))
            guard left > 0 else { return false }
            var item = pollfd(fd: fd, events: Int16(events), revents: 0)
            let ready = poll(&item, 1, left)
            if ready > 0 { return true }
            if ready == 0 || errno != EINTR { return false }
        }
    }

    /// An owner-only socket owned by this user, served by a process of this user.
    static func connect(_ path: String, _ deadline: UInt64, _ step: Int) -> Int32? {
        let uid = getuid()
        var info = stat()
        guard lstat(path, &info) == 0, info.st_mode & mode_t(S_IFMT) == mode_t(S_IFSOCK),
              info.st_uid == uid, info.st_mode & 0o077 == 0 else { return nil }
        var address = sockaddr_un()
        let bytes = Array(path.utf8)
        guard !bytes.contains(0), bytes.count < MemoryLayout.size(ofValue: address.sun_path) else { return nil }
        address.sun_family = sa_family_t(AF_UNIX)
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: bytes) }

        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { return nil }
        var one: Int32 = 1
        let flags = fcntl(fd, F_GETFL)
        guard fcntl(fd, F_SETFD, FD_CLOEXEC) == 0, flags >= 0, fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0,
              setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size)) == 0
        else { Darwin.close(fd); return nil }
        let started = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        if started != 0 {
            var failure: Int32 = 0
            var length = socklen_t(MemoryLayout<Int32>.size)
            guard errno == EINPROGRESS, wait(fd, Int32(POLLOUT), deadline, step),
                  getsockopt(fd, SOL_SOCKET, SO_ERROR, &failure, &length) == 0, failure == 0
            else { Darwin.close(fd); return nil }
        }
        var peerUID = uid_t.max, peerGID = gid_t.max
        guard getpeereid(fd, &peerUID, &peerGID) == 0, peerUID == uid else { Darwin.close(fd); return nil }
        return fd
    }

    static func write(_ fd: Int32, _ bytes: [UInt8], _ deadline: UInt64, _ step: Int) -> Bool {
        var offset = 0
        while offset < bytes.count {
            guard wait(fd, Int32(POLLOUT), deadline, step) else { return false }
            let sent = bytes.withUnsafeBytes { Darwin.send(fd, $0.baseAddress! + offset, bytes.count - offset, 0) }
            if sent > 0 { offset += sent } else if sent < 0 && (errno == EAGAIN || errno == EINTR) { continue }
            else { return false }
        }
        return true
    }

    /// One reply line within responseLimit; nothing may follow its newline.
    /// Tend always ends a reply with a newline, so a peer close before it is a
    /// failure even when the bytes so far would decode.
    static func read(_ fd: Int32, _ deadline: UInt64, _ step: Int) -> Data? {
        var buffer: [UInt8] = []
        var chunk = [UInt8](repeating: 0, count: 4096)
        while true {
            guard wait(fd, Int32(POLLIN), deadline, step) else { return nil }
            let count = chunk.withUnsafeMutableBytes { recv(fd, $0.baseAddress, $0.count, 0) }
            if count > 0 {
                buffer += chunk[..<count]
                guard buffer.count <= LiveTendMailbox.responseLimit else { return nil }
                if let end = buffer.firstIndex(of: 10) {
                    return end > 0 && end == buffer.count - 1 ? Data(buffer[..<end]) : nil
                }
            } else if count == 0 {
                return nil
            } else if errno != EAGAIN && errno != EINTR {
                return nil
            }
        }
    }
}
