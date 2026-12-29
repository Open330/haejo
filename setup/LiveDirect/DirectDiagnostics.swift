import Foundation

enum DirectFault: Error {
    case cancelled, unsupported, window, title, timeout, treeLimit, webArea, secure, unnamed
    case missing, duplicate, disabled, outside, readOnly, changed, occluded, treeChanged
    case contextChanged, slowCheck, stale, focus, foreground, expired, valueChanged
    case focusMoved, focusUncertain
    case attribute(String, Int32)

    var instruction: String {
        switch self {
        case .cancelled: return "중단했습니다."
        case .missing: return "같은 이름의 대상을 찾지 못했습니다. 화면의 이름을 확인하세요."
        case .duplicate: return "이름이 같은 대상이 여러 개입니다. 하나만 보이는 화면에서 다시 요청하세요."
        case .disabled: return "대상이 비활성 상태입니다. 활성화된 뒤 다시 요청하세요."
        case .outside, .occluded: return "대상이 가려졌거나 화면 밖에 있습니다. 대상을 완전히 보이게 하세요."
        case .secure, .readOnly: return "보호되거나 편집할 수 없는 항목입니다. 직접 확인하세요."
        case .timeout, .slowCheck, .stale: return "화면 확인 시간이 지났습니다. 화면이 안정된 뒤 다시 요청하세요."
        case .window, .title, .foreground, .webArea: return "대상 창을 확인할 수 없습니다. 원래 창과 탭을 앞으로 가져오세요."
        case .focusMoved: return "승인 후 초점이 달라져 입력을 멈췄습니다. 입력 위치를 확인하세요."
        case .focusUncertain: return "초점 요청 결과가 불확실해 입력을 멈췄습니다."
        case .focus: return "입력란에 초점을 맞출 수 없습니다. 입력란을 직접 선택하고 다시 요청하세요."
        case .expired: return "승인이 만료됐습니다. 대상을 다시 확인하세요."
        case .changed, .treeChanged, .contextChanged, .valueChanged:
            return "대상 또는 화면 내용이 바뀌었습니다. 변경 내용을 확인하고 다시 요청하세요."
        case .treeLimit, .unnamed, .unsupported, .attribute:
            return "화면 정보를 끝까지 읽지 못했습니다. 더 단순한 화면에서 다시 요청하세요."
        }
    }
}

// Opt-in VM diagnostics. Only pass fixed event names, numeric identities,
// timings and AX attribute keys. Never include a label, URL or field value.
struct DirectTrace: Sendable {
    let id: UInt64
    let phase: String
    static let enabled = ProcessInfo.processInfo.arguments.contains("--direct-trace")
    func log(_ event: @autoclosure () -> String) {
        guard Self.enabled else { return }
        let ms = Int(ProcessInfo.processInfo.systemUptime * 1000)
        let line = "ms=\(ms) generation=\(id) phase=\(phase) \(event())\n"
        try? FileHandle.standardError.write(contentsOf: Data(line.utf8))
    }
}
