import CryptoKit
import Foundation

// Haejo Live agent mode: the person may pin one exact Tend agent as the
// default destination and opt in to quick questions (and, only on top of
// those, quick save and, as a separate consent, quick everyday tasks).
// Nothing here sends, routes, listens or shows anything; a pin is never
// consent, only a way to recognise the same agent again.
//
// On disk there is one dictionary under one key: a schema version, a fresh
// random salt drawn on every pin, a salted digest of all six identity fields,
// a separate salted digest of pane + socket (used only to order a roster) and
// three flags. No destination text, draft or transcript is ever written. Any
// record that is missing, malformed, of an unknown version, carries extra or
// wrongly typed fields or inconsistent flags reads as "no pin, all off".
//
// Version 1 (six keys, no tasks flag) is still read exactly as written, with
// quick tasks always off; it becomes version 2 on its next change. A version 1
// record that carries a tasks key, or a version 2 record without one, is
// rejected. The digest domains keep their v1 tags so an old pin still matches.

@MainActor
final class LiveAgentDefaults {
    nonisolated static let storageKey = "HaejoLiveAgentDefaults"
    nonisolated static let version = 2
    nonisolated static let legacyVersion = 1

    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    var hasPin: Bool { Self.record(in: defaults) != nil }
    var quickQuestions: Bool { Self.record(in: defaults)?.questions ?? false }
    var quickSave: Bool { Self.record(in: defaults)?.save ?? false }
    var quickTasks: Bool { Self.record(in: defaults)?.tasks ?? false }

    /// True only when `target` is exactly, in all six fields, the pinned agent.
    func matches(_ target: LiveAgentDestination) -> Bool {
        guard let record = Self.record(in: defaults), Self.usable(target) else { return false }
        return Self.same(Self.identity(target, salt: record.salt), record.pin)
    }

    /// Pins `target`, replacing any earlier pin and turning every flag off.
    /// An incomplete destination is never pinned; the old pin is cleared instead.
    func pin(_ target: LiveAgentDestination) {
        guard Self.usable(target) else { clear(); return }
        let salt = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
        write(Record(salt: salt, pin: Self.identity(target, salt: salt),
                     order: Self.ordering(target.pane, target.socket, salt: salt),
                     questions: false, save: false, tasks: false))
    }

    func clear() {
        defaults.removeObject(forKey: Self.storageKey)
    }

    /// Off also turns quick save and quick tasks off. Without a valid pin
    /// nothing is turned on.
    func setQuickQuestions(_ enabled: Bool) {
        guard var record = Self.record(in: defaults) else { return }
        record.questions = enabled
        if !enabled {
            record.save = false
            record.tasks = false
        }
        write(record)
    }

    /// Quick save can be on only while quick questions are on.
    func setQuickSave(_ enabled: Bool) {
        guard var record = Self.record(in: defaults) else { return }
        if enabled && !record.questions { return }
        record.save = enabled
        write(record)
    }

    /// Quick everyday tasks are a separate consent: on only while quick
    /// questions are on, and never touching quick save.
    func setQuickTasks(_ enabled: Bool) {
        guard var record = Self.record(in: defaults) else { return }
        if enabled && !record.questions { return }
        record.tasks = enabled
        write(record)
    }

    /// Ordering only: whether pane + socket is the pinned agent's. Never consent.
    nonisolated static func prefers(_ pane: String, _ socket: String) -> Bool {
        prefers(pane, socket, in: .standard)
    }

    nonisolated static func prefers(_ pane: String, _ socket: String, in defaults: UserDefaults) -> Bool {
        guard !pane.isEmpty, !socket.isEmpty, let record = record(in: defaults) else { return false }
        return same(ordering(pane, socket, salt: record.salt), record.order)
    }

    // MARK: - Storage

    private struct Record {
        let salt: Data
        let pin: Data
        let order: Data
        var questions: Bool
        var save: Bool
        var tasks: Bool
    }

    private nonisolated static let legacyFields: Set<String> = ["v", "salt", "pin", "order", "questions", "save"]
    private nonisolated static let fields: Set<String> = ["v", "salt", "pin", "order", "questions", "save", "tasks"]

    private func write(_ record: Record) {
        defaults.set([
            "v": Self.version,
            "salt": record.salt,
            "pin": record.pin,
            "order": record.order,
            "questions": record.questions,
            "save": record.save && record.questions,
            "tasks": record.tasks && record.questions,
        ] as [String: Any], forKey: Self.storageKey)
    }

    private nonisolated static func record(in defaults: UserDefaults) -> Record? {
        guard let stored = defaults.object(forKey: storageKey) as? [String: Any],
              let v = stored["v"], !isBoolean(v), let number = v as? NSNumber,
              CFNumberIsFloatType(number as CFNumber) == false
        else { return nil }
        let current = number.intValue == version
        let legacy = number.intValue == legacyVersion
        guard current || legacy,
              Set(stored.keys) == (current ? fields : legacyFields),
              let salt = digest(stored["salt"]), let pin = digest(stored["pin"]),
              let order = digest(stored["order"]),
              let questions = flag(stored["questions"]), let save = flag(stored["save"]),
              let tasks = current ? flag(stored["tasks"]) : false,
              !save || questions, !tasks || questions
        else { return nil }
        return Record(salt: salt, pin: pin, order: order, questions: questions, save: save, tasks: tasks)
    }

    private nonisolated static func digest(_ value: Any?) -> Data? {
        guard let data = value as? Data, data.count == SHA256.byteCount else { return nil }
        return Data(data)
    }

    private nonisolated static func flag(_ value: Any?) -> Bool? {
        guard let value = value, isBoolean(value) else { return nil }
        return (value as? Bool)
    }

    private nonisolated static func isBoolean(_ value: Any) -> Bool {
        CFGetTypeID(value as CFTypeRef) == CFBooleanGetTypeID()
    }

    // MARK: - Digests

    private nonisolated static func usable(_ target: LiveAgentDestination) -> Bool {
        !target.pane.isEmpty && !target.agentSessionID.isEmpty && !target.socket.isEmpty
    }

    private nonisolated static func identity(_ target: LiveAgentDestination, salt: Data) -> Data {
        hash("haejo.live.agent-defaults.v1.identity", salt: salt,
             [target.pane, target.agentSessionID, target.kind, target.project, target.session, target.socket])
    }

    private nonisolated static func ordering(_ pane: String, _ socket: String, salt: Data) -> Data {
        hash("haejo.live.agent-defaults.v1.order", salt: salt, [pane, socket])
    }

    /// SHA-256 over a domain tag, the salt and each field, every part prefixed
    /// with its byte length, so no two different field lists share an input.
    private nonisolated static func hash(_ domain: String, salt: Data, _ parts: [String]) -> Data {
        var hasher = SHA256()
        func add(_ bytes: Data) {
            var length = UInt64(bytes.count).bigEndian
            withUnsafeBytes(of: &length) { hasher.update(bufferPointer: $0) }
            hasher.update(data: bytes)
        }
        add(Data(domain.utf8))
        add(salt)
        var count = UInt64(parts.count).bigEndian
        withUnsafeBytes(of: &count) { hasher.update(bufferPointer: $0) }
        for part in parts { add(Data(part.utf8)) }
        return Data(hasher.finalize())
    }

    private nonisolated static func same(_ a: Data, _ b: Data) -> Bool {
        guard a.count == b.count else { return false }
        var difference: UInt8 = 0
        for (x, y) in zip(a, b) { difference |= x ^ y }
        return difference == 0
    }
}
