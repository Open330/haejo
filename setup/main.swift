import AppKit

private let contentWidth: CGFloat = 580
private let scrollerWidth = NSScroller.scrollerWidth(for: .regular, scrollerStyle: .legacy)
private var mainWidth: CGFloat { contentWidth + 64 + scrollerWidth }
private let mutedText = adaptive(NSColor(srgbRed: 0.30, green: 0.33, blue: 0.31, alpha: 1),
                                 NSColor(srgbRed: 0.77, green: 0.80, blue: 0.78, alpha: 1))
private let successText = adaptive(NSColor(srgbRed: 0.12, green: 0.40, blue: 0.23, alpha: 1),
                                   NSColor(srgbRed: 0.48, green: 0.86, blue: 0.60, alpha: 1))

private func adaptive(_ light: NSColor, _ dark: NSColor) -> NSColor {
    NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light }
}
private let coral = NSColor(srgbRed: 250/255, green: 107/255, blue: 59/255, alpha: 1)
private let canvas = adaptive(NSColor(srgbRed: 246/255, green: 244/255, blue: 237/255, alpha: 1),
                              NSColor(srgbRed: 0.09, green: 0.11, blue: 0.095, alpha: 1))

private let ink = NSColor(srgbRed: 27/255, green: 33/255, blue: 28/255, alpha: 1)

/// The coral primary button, drawn by Haejo rather than by AppKit's bezel.
/// AppKit paints white text on a custom bezel colour (about 2.9:1 on coral) and
/// drops the colour entirely while the window is inactive, e.g. while System
/// Settings is in front. Ink on coral is 5.65:1 in every window state and theme.
final class CoralButton: NSButton {
    private var styling = false
    override var title: String { didSet { styleTitle() } }
    override var isEnabled: Bool { didSet { styleTitle(); needsDisplay = true } }
    override var isHighlighted: Bool { didSet { needsDisplay = true } }
    override var wantsUpdateLayer: Bool { true }
    convenience init(title: String, target: AnyObject?, action: Selector?) {
        self.init(frame: .zero)
        self.title = title; self.target = target; self.action = action
        isBordered = false; wantsLayer = true
        layer?.cornerRadius = 6
        font = NSFont.systemFont(ofSize: NSFont.systemFontSize, weight: .medium)
        styleTitle()
    }
    override var intrinsicContentSize: NSSize {
        let text = attributedTitle.size()
        return NSSize(width: ceil(text.width) + 28, height: max(28, ceil(text.height) + 10))
    }
    override func updateLayer() {
        // Pressed lightens rather than darkens, so ink stays above 4.5:1 (6.55:1).
        let fill = isHighlighted ? coral.blended(withFraction: 0.15, of: .white) ?? coral : coral
        layer?.backgroundColor = (isEnabled ? fill : fill.withAlphaComponent(0.35)).cgColor
    }
    func styleTitle() {
        guard !styling else { return }
        styling = true; defer { styling = false }
        let paragraph = NSMutableParagraphStyle(); paragraph.alignment = .center
        let styled = NSAttributedString(string: title, attributes: [
            .foregroundColor: isEnabled ? ink : ink.withAlphaComponent(0.45),
            .font: font ?? NSFont.systemFont(ofSize: NSFont.systemFontSize),
            .paragraphStyle: paragraph])
        attributedTitle = styled
        attributedAlternateTitle = styled
        setAccessibilityLabel(title)        // follows "이 버전으로 연결", "연결 중…" etc.
        invalidateIntrinsicContentSize()
    }
}

class SurfaceStack: NSStackView {
    var fill: NSColor = .controlBackgroundColor { didSet { needsDisplay = true } }
    var outline: NSColor = .separatorColor { didSet { needsDisplay = true } }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        effectiveAppearance.performAsCurrentDrawingAppearance {
            layer?.backgroundColor = fill.cgColor
            layer?.borderColor = outline.cgColor
        }
    }
    override func viewDidChangeEffectiveAppearance() { super.viewDidChangeEffectiveAppearance(); needsDisplay = true }
}

/// A top-anchored document keeps the heading visible when the window shrinks.
final class DocumentStack: SurfaceStack {
    override var isFlipped: Bool { true }
}

/// Balance the side margins when the optional vertical scroller is hidden.
final class CenteredClipView: NSClipView {
    override func constrainBoundsRect(_ proposedBounds: NSRect) -> NSRect {
        var rect = super.constrainBoundsRect(proposedBounds)
        if let documentView, documentView.frame.width < rect.width {
            rect.origin.x = (documentView.frame.width - rect.width) / 2
        }
        return rect
    }
}

/// The helper's icon, draggable as its file URL into a System Settings list.
final class HelperIcon: NSImageView, NSDraggingSource {
    var helperURL: URL?
    /// Off where System Settings takes no dropped app.
    var draggable = true { didSet { window?.invalidateCursorRects(for: self) } }
    override func mouseDown(with event: NSEvent) {
        guard draggable, let item = draggingItem() else { return }
        beginDraggingSession(with: [item], event: event, source: self)
    }
    func draggingItem() -> NSDraggingItem? {
        guard let url = helperURL else { return nil }
        let item = NSDraggingItem(pasteboardWriter: url as NSURL)
        item.setDraggingFrame(bounds, contents: image)
        return item
    }
    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation { .copy }
    override func resetCursorRects() { if draggable { addCursorRect(bounds, cursor: .openHand) } }
}

func label(_ text: String, size: CGFloat, weight: NSFont.Weight = .regular,
           color: NSColor = .labelColor, width: CGFloat? = nil) -> NSTextField {
    let field = NSTextField(wrappingLabelWithString: text)
    field.font = .systemFont(ofSize: size, weight: weight)
    field.textColor = color
    field.setContentCompressionResistancePriority(.required, for: .vertical)
    field.setContentHuggingPriority(.required, for: .vertical)
    if let width {
        field.preferredMaxLayoutWidth = width
        field.widthAnchor.constraint(equalToConstant: width).isActive = true
    }
    return field
}

func symbol(_ name: String, _ color: NSColor, size: CGFloat = 20) -> NSImage? {
    // Filled symbols have two layers: keep the glyph (✓) white on the color.
    let colors: [NSColor] = name.hasSuffix(".fill") ? [.white, color] : [color]
    let config = NSImage.SymbolConfiguration(pointSize: size, weight: .medium)
        .applying(.init(paletteColors: colors))
    return NSImage(systemSymbolName: name, accessibilityDescription: nil)?.withSymbolConfiguration(config)
}

/// One permission: what it is, why, where — and its live state.
final class PermissionRow: SurfaceStack {
    let permission: Permission
    let status = NSImageView()
    let detail: NSTextField
    let action: NSButton
    let completed = label("허용됨", size: 13, weight: .semibold, color: successText)
    init(_ permission: Permission, target: AnyObject, selector: Selector) {
        self.permission = permission
        let padding: CGFloat = 18
        let gap: CGFloat = 14
        let iconSize: CGFloat = 24
        let actionWidth: CGFloat = 118
        let textWidth = contentWidth - 2 * padding - 2 * gap - iconSize - actionWidth
        detail = label("", size: 11, color: mutedText, width: textWidth)
        action = NSButton(title: "켜기", target: target, action: selector)
        super.init(frame: .zero)
        orientation = .horizontal
        alignment = .top
        spacing = gap
        edgeInsets = NSEdgeInsets(top: padding, left: padding, bottom: padding, right: padding)
        wantsLayer = true
        layer?.cornerRadius = 12
        layer?.borderWidth = 1
        layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor
        // The native image view's alignment rect can vary with the symbol.
        // Keep the row's geometry tied to a plain fixed-size slot instead.
        let statusSlot = NSView(frame: NSRect(x: 0, y: 0, width: iconSize, height: iconSize))
        status.frame = statusSlot.bounds
        status.autoresizingMask = [.width, .height]
        status.imageAlignment = .alignCenter
        status.imageScaling = .scaleProportionallyDown
        statusSlot.addSubview(status)
        NSLayoutConstraint.activate([
            statusSlot.widthAnchor.constraint(equalToConstant: iconSize),
            statusSlot.heightAnchor.constraint(equalToConstant: iconSize)
        ])
        let text = NSStackView(views: [
            label(permission.title, size: 15, weight: .semibold, width: textWidth),
            label(permission == .control ? "버튼을 누르고 글자를 입력합니다." : "작업에 필요한 앱 화면을 확인합니다.", size: 13, color: mutedText, width: textWidth),
            detail])
        text.orientation = .vertical; text.alignment = .leading; text.spacing = 6
        text.setContentCompressionResistancePriority(.required, for: .vertical)
        heightAnchor.constraint(greaterThanOrEqualToConstant: 96).isActive = true
        action.bezelStyle = .rounded
        action.widthAnchor.constraint(equalToConstant: actionWidth).isActive = true
        action.setAccessibilityLabel("\(permission.title) 설정 열기")
        completed.widthAnchor.constraint(equalToConstant: actionWidth).isActive = true
        completed.alignment = .right
        let actions = NSStackView(views: [action, completed])
        actions.orientation = .vertical; actions.alignment = .centerX
        addArrangedSubview(statusSlot); addArrangedSubview(text); addArrangedSubview(actions)
        widthAnchor.constraint(equalToConstant: contentWidth).isActive = true
    }
    func showApp(_ app: URL) {
        detail.stringValue = "허용할 앱: " + permissionAppName(app)
        detail.toolTip = permission.location()
    }
    required init?(coder: NSCoder) { nil }

    enum Look { case needed, current, waiting, granted, unknown }
    func show(_ look: Look) {
        let border: NSColor
        action.isHidden = look == .granted
        completed.isHidden = look != .granted
        switch look {
        case .granted:
            status.image = symbol("checkmark.circle.fill", .systemGreen)
            action.title = "완료"; action.isEnabled = false; border = .separatorColor
        case .waiting:
            status.image = symbol("hourglass.circle", .systemOrange)
            action.title = "설정 다시 열기"; action.isEnabled = true; border = .systemOrange
        case .current:
            status.image = symbol("circle", .systemOrange)
            action.title = "설정 열기"; action.isEnabled = true; border = .systemOrange
        case .needed:
            status.image = symbol("circle", mutedText)
            action.title = "설정 열기"; action.isEnabled = true; border = .separatorColor
        case .unknown:
            status.image = symbol("questionmark.circle", mutedText)
            action.title = "설정 열기"; action.isEnabled = true; border = .separatorColor
        }
        outline = border
        status.setAccessibilityLabel(look == .granted ? "켜짐" : look == .unknown ? "확인되지 않음" : "꺼짐")
    }
}

/// The small window beside System Settings: drag this, flip that switch — or,
/// from macOS 27.3, add this app with + and pick the apps it may control.
final class AccessoryPanel: NSPanel {
    let heading = label("", size: 15, weight: .semibold, width: 268)
    let state = label("", size: 12, color: mutedText, width: 268)
    let icon = HelperIcon()
    private(set) var app: URL
    let name = label("", size: 14, weight: .semibold, width: 268)
    let identity = label("", size: 12, color: mutedText, width: 268)
    let steps = label("", size: 13, width: 268)
    let dropArrow = NSImageView()
    var dropHeight: NSLayoutConstraint!
    let dropWhere = label("", size: 12, width: 204)
    let dropHint = label("", size: 11, color: mutedText, width: 204)
    let source = label("", size: 13, weight: .semibold, width: 268)
    let fallback = label("", size: 12, color: mutedText, width: 268)
    private var helpTitle = ""
    var document: DocumentStack!
    var scroll: NSScrollView!
    var reviewScreen: CGRect?
    var reposition: (() -> Void)?
    var alternative: NSStackView!
    var helpButton: NSButton!
    init(helper: URL) {
        self.app = helper
        super.init(contentRect: NSRect(x: 0, y: 0, width: 300, height: 480),
                   styleMask: [.titled, .closable, .utilityWindow, .nonactivatingPanel],
                   backing: .buffered, defer: false)
        title = "Haejo 권한 도우미"
        backgroundColor = canvas
        level = .floating; hidesOnDeactivate = false; isReleasedWhenClosed = false
        becomesKeyOnlyIfNeeded = true
        standardWindowButton(.closeButton)?.setAccessibilityIdentifier("haejo.permission-guide.close")
        collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        icon.helperURL = helper
        icon.image = NSWorkspace.shared.icon(forFile: helper.path)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.widthAnchor.constraint(equalToConstant: 80).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 80).isActive = true
        name.alignment = .center
        source.alignment = .center
        dropArrow.image = symbol("arrow.left", coral, size: 24)
        dropArrow.widthAnchor.constraint(equalToConstant: 24).isActive = true
        dropArrow.heightAnchor.constraint(equalToConstant: 30).isActive = true
        let dropText = NSStackView(views: [dropWhere, dropHint])
        dropText.orientation = .vertical; dropText.alignment = .leading; dropText.spacing = 6
        let dropBox = SurfaceStack(views: [dropArrow, dropText])
        dropBox.orientation = .horizontal; dropBox.alignment = .centerY; dropBox.spacing = 8
        dropBox.edgeInsets = NSEdgeInsets(top: 12, left: 10, bottom: 12, right: 10)
        dropHeight = dropBox.heightAnchor.constraint(greaterThanOrEqualToConstant: 64)
        dropHeight.isActive = true
        dropBox.wantsLayer = true
        dropBox.layer?.cornerRadius = 10
        dropBox.fill = adaptive(NSColor(srgbRed: 1, green: 0.94, blue: 0.89, alpha: 1),
                                NSColor(srgbRed: 0.25, green: 0.17, blue: 0.12, alpha: 1))
        helpButton = NSButton(title: "", target: nil, action: nil)
        helpButton.target = self; helpButton.action = #selector(toggleHelp)
        helpButton.bezelStyle = .rounded
        let reveal = NSButton(title: "Finder에서 이 앱 보기", target: nil, action: nil)
        reveal.target = self; reveal.action = #selector(revealHelper)
        reveal.bezelStyle = .rounded
        let copy = NSButton(title: "이 앱 위치 복사", target: nil, action: nil)
        copy.target = self; copy.action = #selector(copyHelperPath)
        copy.bezelStyle = .rounded
        let approval = label("암호나 Touch ID를 요청하면 Mac 로그인에 쓰는 방법으로 승인하세요. macOS가 앱 재시작을 요청하면 안내를 따라 주세요.", size: 11, color: mutedText, width: 268)
        heading.alignment = .center; state.alignment = .center
        alternative = NSStackView(views: [reveal, copy, fallback])
        alternative.orientation = .vertical; alternative.alignment = .centerX; alternative.spacing = 8
        alternative.isHidden = true
        let stack = DocumentStack(views: [heading, source, icon, name, identity, dropBox, steps, helpButton, alternative, approval, state])
        stack.wantsLayer = true; stack.fill = canvas
        stack.orientation = .vertical; stack.alignment = .centerX; stack.spacing = 14
        stack.edgeInsets = NSEdgeInsets(top: 16, left: 16, bottom: 16, right: 16)
        document = stack
        stack.translatesAutoresizingMaskIntoConstraints = false
        stack.widthAnchor.constraint(equalToConstant: 300).isActive = true
        scroll = NSScrollView()
        scroll.contentView = CenteredClipView()
        scroll.drawsBackground = true; scroll.backgroundColor = canvas
        scroll.contentView.drawsBackground = true; scroll.contentView.backgroundColor = canvas
        scroll.hasVerticalScroller = true; scroll.autohidesScrollers = true
        scroll.scrollerStyle = .legacy; scroll.documentView = stack
        contentView = scroll
        fitContent()
    }
    @objc func toggleHelp() {
        alternative.isHidden.toggle()
        helpButton.title = alternative.isHidden ? helpTitle : "다른 방법 접기"
        fitContent()
    }
    func fitContent() {
        guard let document, let scroll else { return }
        let top = frame.maxY
        let screen = reviewScreen ?? self.screen?.visibleFrame ?? NSScreen.main?.visibleFrame
            ?? CGRect(x: 0, y: 0, width: 1280, height: 800)
        document.layoutSubtreeIfNeeded()
        let size = document.fittingSize
        document.setFrameSize(size)
        let chrome = frame.height - (contentView?.frame.height ?? 0)
        setContentSize(NSSize(width: size.width + scrollerWidth, height: min(size.height, screen.height - chrome - 24)))
        let x = max(screen.minX + 12, min(frame.minX, screen.maxX - frame.width - 12))
        let y = max(screen.minY + 12, min(top - frame.height, screen.maxY - frame.height - 12))
        setFrameOrigin(NSPoint(x: x, y: y))
        scroll.contentView.scroll(to: .zero)
        scroll.reflectScrolledClipView(scroll.contentView)
        reposition?()
    }
    @objc func revealHelper() {
        NSWorkspace.shared.activateFileViewerSelecting([app])
    }
    @objc func copyHelperPath() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(app.path, forType: .string)
        state.stringValue = "위치를 복사했어요. + 버튼의 파일 선택 창에서 사용하세요."
        fitContent()
    }
    // This panel contains drag targets and buttons, never keyboard input.
    // Keep password/Touch ID sheets and System Settings as the key window.
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    func pointTowardSettings(_ frame: CGRect) {
        let direction = frame.midX < self.frame.midX ? "arrow.left" : "arrow.right"
        dropArrow.image = symbol(direction, coral, size: 24)
        dropArrow.setAccessibilityLabel("옆의 시스템 설정 창에서 진행하세요")
    }
    /// The grant registered, but the sheet that chooses the apps is still open.
    func showGrantedInSheet() {
        // Asked on every watch tick; fitting again would scroll the steps away.
        let text = "앱이 추가됐어요. 3번까지 마치고 ‘완료’를 누르면 Haejo로 돌아갑니다."
        guard state.stringValue != text else { return }
        state.stringValue = text
        fitContent()
    }
    func show(for permission: Permission, app: URL, perApp: Bool) {
        let choosing = permission == .control && perApp
        // 27.3's screen list takes no dropped app either, not even from Finder.
        let adding = permission == .screen && perApp
        self.app = app
        icon.helperURL = app
        icon.image = NSWorkspace.shared.icon(forFile: app.path)
        icon.draggable = !perApp
        icon.setAccessibilityLabel(choosing
            ? "\(permissionAppName(app)). 시스템 설정의 + 메뉴에서 이 이름을 고르세요."
            : adding ? "\(permissionAppName(app)). 시스템 설정의 +를 누르고 이 앱을 고르세요."
            : "\(permissionAppName(app)). 이 아이콘을 옆 시스템 설정 창의 앱 목록으로 끌어다 놓으세요.")
        icon.toolTip = perApp ? nil : "이 아이콘을 누른 채 설정 창의 앱 목록으로 옮긴 뒤 놓으세요."
        source.stringValue = choosing ? "1. 목록 아래 +를 누르고 이 앱을 고르세요"
            : adding ? "1. 위쪽 목록 바로 아래의 +를 누르세요" : "1. 이 앱 아이콘을 끌어오세요"
        name.stringValue = permissionAppName(app)
        identity.stringValue = choosing
            ? "+ 메뉴의 ‘최근 요청(Recently Requested)’ 아래에 있어요."
            : adding
            ? "목록에 이 앱이 이미 있으면 옆 스위치만 켜세요."
            : permission == .control
            ? "Haejo의 앱 조작 도우미입니다. 아래 앱 이름을 설정 목록에서 찾아 허용하세요."
            : "이 Haejo 앱에 화면 캡처를 허용합니다. 같은 앱이 있으면 스위치만 켜세요."
        dropWhere.stringValue = choosing
            ? "2. ‘앱 선택(Choose Apps)’을 누르고, 새 창의 +로 Haejo가 조작할 앱을 추가하세요."
            : adding
            ? "2. Mac 암호를 입력한 뒤, 열리는 창에서 ‘\(permissionAppName(app))’를 고르고 ‘추가(Add)’를 누르세요."
            : permission == .screen
            ? "2. 옆의 ‘시스템 설정’ 창\n위쪽 ‘화면 및 시스템 오디오 기록’의 앱 목록 안에 놓으세요."
            : "2. 옆의 ‘시스템 설정’ 창\n‘손쉬운 사용 / Device Control and Data Access’의 앱 목록 안에 놓으세요."
        dropHint.stringValue = choosing
            ? "첫 작업에는 텍스트 편집기(TextEdit)가 필요해요. 앱을 하나도 추가하지 않고 닫으면 권한이 켜지지 않아요."
            : adding
            ? "아래쪽 ‘시스템 오디오 녹음만(System Audio Recording Only)’의 +가 아니에요. 이 목록에는 앱을 끌어다 놓을 수 없어요."
            : "앱 이름과 스위치가 줄지어 있는 목록의 빈 곳이나 행 사이에 놓으세요."
        dropWhere.invalidateIntrinsicContentSize(); dropHint.invalidateIntrinsicContentSize()
        dropHeight.constant = dropWhere.fittingSize.height + dropHint.fittingSize.height + 30
        steps.stringValue = choosing
            ? "3. 앱 옆 ‘먼저 물어보기(Ask First)’를 ‘항상(Always)’으로 바꾸고 ‘완료(Done)’를 누르세요. 그대로 두면 macOS가 다시 물을 때 작업이 멈춰요."
            : adding
            ? "3. ‘\(permissionAppName(app))’ 옆 스위치가 꺼져 있으면 켜세요."
            : "3. ‘\(permissionAppName(app))’ 옆 스위치를 켜세요."
        fallback.stringValue = (choosing
            ? "+ 메뉴에서 ‘앱 선택…(Choose App…)’을 누르세요. 먼저 ‘이 앱 위치 복사’를 누르고, "
            : adding
            ? "‘이 앱 위치 복사’를 누르고, "
            : "Finder에서 선택된 앱을 끌어다 놓아도 됩니다.\n+ 버튼을 쓸 때는 ‘이 앱 위치 복사’를 누르고, ")
            + "파일 선택 창에서 Shift + Command + G를 누른 다음 Command + V → Return으로 이동해 ‘\(perApp ? "추가" : "열기")’를 누르세요."
        helpTitle = choosing ? "메뉴에 없나요? 다른 방법 보기"
            : adding ? "창에 이 앱이 없나요? 다른 방법 보기" : "드래그가 안 되나요? 다른 방법 보기"
        heading.stringValue = "\(permission.title) 권한 켜기"
        state.stringValue = perApp ? "앱을 추가하면 자동으로 확인합니다." : "스위치가 켜지면 자동으로 확인합니다."
        alternative.isHidden = true
        helpButton.title = helpTitle
        fitContent()
        state.textColor = mutedText
    }
}

final class Setup: NSObject, NSApplicationDelegate, NSWindowDelegate {
    var window: NSWindow!
    var contentStack: NSStackView!
    var scrollView: NSScrollView!
    var panel: AccessoryPanel!
    var rows: [PermissionRow] = []
    var state = SetupState()
    var notice: String?
    var known = false                        // has a receipt ever been read?
    var root: URL!
    var helper: URL!
    var bundledRuntime = false
    var setupApp = Bundle.main.bundleURL
    var snapshotAssets: URL?
    func appFor(_ permission: Permission) -> URL {
        permissionApp(permission, helper: helper, setupApp: setupApp, bundledRuntime: bundledRuntime)
    }
    let status = label("", size: 12, color: mutedText, width: contentWidth)
    let message = label("", size: 12, color: mutedText, width: contentWidth - 32)
    let badge = label("확인 중", size: 12, weight: .semibold)
    let badgeIcon = NSImageView()
    let scopeInfo = label("환경 변수로 지정한 위치에 연결합니다. 에이전트가 기본으로 찾는 위치와 다를 수 있어요.", size: 11, color: mutedText, width: contentWidth - 32)
    let connectionInfo = label("", size: 12, color: mutedText, width: contentWidth - 32)
    var connection: AgentConnection = .missing
    var installing = false
    var refreshButton: NSButton!
    var exampleButton: NSButton!
    var agentGuideButton: NSButton!
    var allowFirstTaskAppButton: NSButton!
    var firstRequest: String {
        let launcher = root?.appendingPathComponent("launcher/haejo").path ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/haejo").path
        return """
        Haejo의 첫 작업을 실행해주세요. 목표는 새 TextEdit 문서에 Hello, World!와 다음 줄 Haejo로 작성했습니다.를 입력하고 확인하는 것입니다.
        실행할 명령은 하나입니다:
        \(firstRunShellQuote(launcher)) first-run --helper --yes
        이 명령이 꺼진 TextEdit 실행, 새 문서 생성, 두 줄 입력, 새 관찰로 확인하고 TextEdit 결과를 앞으로 표시하는 것까지 처리합니다. 기존 문서를 수정하거나 저장 명령을 실행하지 않습니다. --yes는 이 고정된 첫 작업의 새 문서 입력을 승인합니다.
        빠른 실행 지침:
        1. 첫 시도는 별도 스킬·문서·예제 탐색 없이 위 명령을 바로 실행하세요. 실패하면 복구에 필요한 명령이나 Flow를 사용해 목표를 완료하세요.
        2. 도구가 실행 세션 ID를 반환하면 같은 세션에서 완료를 기다리세요. 명령을 다시 보내면 문서가 중복될 수 있으니 재실행하지 마세요.
        3. status=text_verified는 두 줄 입력 확인, foreground_verified=true는 결과 표시 확인입니다. 입력은 됐지만 결과가 뒤에 있다면 반환된 window_title로 TextEdit 창을 앞으로 가져오세요. persistent_commit_verified=false는 저장하지 않았다는 뜻이며 이 작업에 저장은 필요 없습니다. 완료 후 짧게 알리세요.
        4. 실패하면 stage·error·hint·recovery_steps를 확인하고 현재 TextEdit 상태를 관찰해 같은 작업을 계속 해결하세요. launch·observe·new_document·new_document_identity·authorize 단계는 텍스트 입력 전입니다. TextEdit를 앞으로 가져오거나 파일 선택 창의 ‘새 문서’ 버튼을 사용하고, 필요하면 첫 명령을 한 번 다시 실행하거나 Haejo Flow로 새 문서 생성과 입력을 완료하세요. 별도 확인을 받으려고 멈출 필요는 없습니다.
        5. write·verify 단계에서 실패했다면 반환된 window_title·window_id와 새 관찰로 해당 문서 내용을 확인하세요. 문구가 이미 들어갔다면 결과를 검증하고 앞으로 보여주고, 빠진 내용은 새로 만든 해당 문서에서 완성하세요. 로그인·OS 권한은 실제 오류가 그 문제를 명시할 때만 요청하세요. 복구 가능한 메뉴·창 오류를 사용자에게 떠넘기지 마세요.
        """
    }
    var permissionDetails = false
    var permissionDetailsButton: NSButton!
    let permissionTitle = label("앱 조작 권한", size: 15, weight: .semibold)
    var readDesktopSession: () -> DesktopSession = DesktopSession.current
    let desktopStatus = label("", size: 12, color: mutedText, width: contentWidth)
    private var lastDesktopSession: DesktopSession?
    let firstRunTitle = label("첫 작업", size: 15, weight: .semibold)
    let screenStatus = label("", size: 12, color: mutedText, width: contentWidth)
    var firstRunLaunchControls: NSStackView!
    let firstRunHint = label("", size: 12, color: mutedText, width: contentWidth - 32)
    var detectedAgents: [FirstRunAgent] = []
    /// The failure on screen and the state it was about; it goes when that state does.
    var shownConnectionFailure: (text: String, connection: AgentConnection)?
    var agentPicker: NSPopUpButton!
    var startFirstRunButton: NSButton!
    var askFirstButton: NSButton!
    var startingFirstRun = false
    // A launched session holds the button briefly (firstRunStartState); the
    // hold always ends, so the button never stays disabled.
    var firstRunStartedAt: Date?
    var firstRunLauncher: URL?
    var firstRunTimer: Timer?
    /// One reading of the hold for render, start and tick alike.
    var firstRunLaunch: FirstRunStart {
        firstRunStartState(startedAt: firstRunStartedAt,
            launcherExists: firstRunLauncher.map { FileManager.default.fileExists(atPath: $0.path) } ?? false,
            now: Date())
    }
    var statusItem: NSStatusItem?
    var statusMenuTitle: NSMenuItem?
    var runtimeMenuTitle: NSMenuItem?
    var runtimeStop: NSMenuItem?
    var runtimeObserver: NSObjectProtocol?
    var runtimeTimer: Timer?
    var runtimeRuns: [String:(HaejoRuntimeStatus.Run, Date)] = [:]
    /// One row per live run, kept by run id so an open submenu survives refresh.
    var runtimeRunItems: [String:NSMenuItem] = [:]
    var connectButton: NSButton!
    var watch: PermissionWatch?
    var watchTimer: Timer?
    var placeTimer: Timer?
    var permissionGuideID: UUID?
    var settingsAnchorID: CGWindowID?
    var settingsWindowSeen = false
    // Set when the person drags the guide; it then stays where they put it.
    var guideMovedByPerson = false
    /// Dialogs open over System Settings' main window (Cocoa coordinates).
    var settingsDialogFrames: [CGRect] = []
    var perAppControl = controlIsPerApp()
    var sheetWasOpen = false
    var resume = SetupResume(marker: FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/Haejo/resume-setup"))
    var resumeDisarmID: UUID?
    var connectionSection: NSView?
    var firstRunSection: NSView?
    let settingsWaitHint = "시스템 설정 창을 찾지 못했어요. Dock에서 시스템 설정을 열어 주세요."
    var checkInFlight = false
    var pollTimer: Timer?
    var reportDirectory: URL?
    var activityCenter: ActivityCenter?
#if HAEJO_LIVE
    /// Created on the first menu choice only; never at launch.
    var liveController: LiveController?
    /// Live work the menu can stop, also before a helper reports a run.
    var liveBusy: Bool {
        guard let live = liveController else { return false }
        return MainActor.assumeIsolated { live.isBusy }   // menu updates run on the main thread
    }
    /// The agent panel, likewise created on first use only.
    var agentController: LiveAgentController?
#else
    var liveBusy: Bool { false }
#endif
    var snapshot: (URL, SetupState, Permission?)?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        if let i = args.firstIndex(of:"--activity-snapshot"), i + 1 < args.count,
           let f = args.firstIndex(of:"--activity-fixture"), f + 1 < args.count {
            let center = ActivityCenter(store:ActivityStore(root:URL(fileURLWithPath:args[f+1])),refreshAutomatically:false)
            if args.contains("--dark") { NSApp.appearance = NSAppearance(named:.darkAqua) }
            do { try center.snapshot(to:URL(fileURLWithPath:args[i+1]),settingsPage:args.contains("--settings-page"),memoryPage:args.contains("--memory-page"),size:args.contains("--compact") ? NSSize(width:900,height:600) : NSSize(width:1060,height:700)) }
            catch { FileHandle.standardError.write(Data("Activity snapshot failed\n".utf8)); exit(1) }
            NSApp.terminate(nil); return
        }
        if let request = snapshotRequest() { renderSnapshot(request); return }
        // A link into a mounted installer disappears when that image is ejected.
        // Require a writable installed copy before permission or skill setup.
        if (try? Bundle.main.bundleURL.resourceValues(forKeys: [.volumeIsReadOnlyKey]))?.volumeIsReadOnly == true {
            let alert = NSAlert()
            alert.messageText = "먼저 Haejo를 Applications로 옮겨 주세요"
            alert.informativeText = "설치 이미지 안에서는 설정을 진행하지 않습니다. Haejo.app을 Applications 폴더로 끌어다 놓은 뒤, 옮긴 앱을 다시 열어 주세요."
            alert.addButton(withTitle: "Applications 폴더 열기")
            alert.addButton(withTitle: "닫기")
            if alert.runModal() == .alertFirstButtonReturn {
                NSWorkspace.shared.open(URL(fileURLWithPath: "/Applications", isDirectory: true))
            }
            NSApp.terminate(nil); return
        }
        guard let config = Bundle.main.url(forResource: "runtime", withExtension: "json"),
              let data = try? Data(contentsOf: config),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: String],
              let resources = Bundle.main.resourceURL,
              let runtime = setupRuntimeRoot(object, resources: resources) else {
            let alert = NSAlert()
            alert.messageText = "Haejo를 시작할 수 없어요"
            alert.informativeText = "앱에 필요한 파일을 찾지 못했습니다. 설치 이미지에서 Haejo.app 전체를 Applications 폴더로 다시 옮긴 뒤 열어 주세요."
            alert.addButton(withTitle: "닫기"); alert.runModal()
            NSApp.terminate(nil); return
        }
        root = runtime
        bundledRuntime = object["bundledRoot"] == "runtime"
        helper = root.appendingPathComponent("helper/Haejo Helper.app")
        ApprovalCenter.shared.trustHelper(helper)
        MenuApprovalHooks.enforcing = { ApprovalCenter.shared.store.enforcing }
        MenuApprovalHooks.anchorLost = { ApprovalCenter.shared.store.anchorLost }
        MenuApprovalHooks.setEnforcing = { on, confirm in
            ApprovalCenter.shared.setEnforcing(on) { list in
                let keep = confirm(list.map { "\($0.name) — \($0.host)" })
                return zip(list, keep).filter { $0.1 }.map { $0.0 }
            }
        }
        refreshConnection()
        build()
        installMenus()
        ApprovalCenter.shared.refresh()
        // Background launches keep the settings surface out of the user's way.
        // The menu bar remains available; a normal open or menu click shows it.
        let background = CommandLine.arguments.contains("--background")
        // macOS quit Haejo for the screen capture switch: continue that setup.
        let resuming = !background && resume.consume(pid: getpid())
        if resuming { watch = PermissionWatch(permission: .screen, started: Date()); startWatchTimer() }
        switch launchSurface(background: background, resuming: resuming, connected: connection == .current) {
        case .workspace: presentHome(current: false)
        case .setup: showSetup()
        case .none: break
        }
        // Reading the helper's receipt requests nothing and changes nothing;
        // it is what lets every row start out true. Permission requests still
        // wait for their own click.
        check()
        // Linking the command and skill needs no permission, so do it now:
        // an agent can use Haejo (and `haejo doctor` for the permissions)
        // the moment the app has been opened once.
        if connection == .missing { installConnection(automatic: true) }
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        // Back from System Settings: say what changed without being asked.
        if helper != nil { refreshConnection(); check() }
#if HAEJO_LIVE
        // After the refresh, so a permission watch it starts keeps the home as it is.
        returnAsideHome()
#endif
    }

    func build(standalonePreview: Bool = false) {
        panel = AccessoryPanel(helper: helper)
        panel.delegate = self
        panel.reposition = { [weak self] in if self?.panel.isVisible == true { self?.placeAccessory() } }
        let stack = DocumentStack(); stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 10
        let margin: CGFloat = standalonePreview ? 32 : 0
        stack.edgeInsets = NSEdgeInsets(top: standalonePreview ? 18 : 0, left: margin, bottom: 18, right: margin)
        stack.wantsLayer = true
        stack.fill = standalonePreview ? canvas : .clear
        contentStack = stack
        stack.translatesAutoresizingMaskIntoConstraints = false
        let scroll = NSScrollView()
        if standalonePreview { scroll.contentView = CenteredClipView() }
        scroll.drawsBackground = standalonePreview; scroll.backgroundColor = canvas
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true; scroll.scrollerStyle = .legacy
        scroll.documentView = stack
        scroll.contentView.drawsBackground = standalonePreview; scroll.contentView.backgroundColor = canvas
        stack.widthAnchor.constraint(equalToConstant: contentWidth + 2 * margin).isActive = true
        scrollView = scroll
        let logo = NSImageView()
        let assets = snapshotAssets ?? root.appendingPathComponent("docs/assets")
        let asset = Bundle.main.url(forResource: "haejo-app", withExtension: "icns")
            ?? (FileManager.default.fileExists(atPath: assets.appendingPathComponent("haejo-app.icns").path)
                ? assets.appendingPathComponent("haejo-app.icns") : assets.appendingPathComponent("haejo-logo.svg"))
        logo.image = NSImage(contentsOf: asset)
        if let image = logo.image { NSApp.applicationIconImage = image }
        logo.imageScaling = .scaleProportionallyUpOrDown
        logo.widthAnchor.constraint(equalToConstant: 38).isActive = true
        logo.heightAnchor.constraint(equalToConstant: 38).isActive = true
        logo.setAccessibilityLabel("Haejo 로고")
        let brand = label("Haejo", size: 28, weight: .bold)
        let spacer = NSView()
        let chip = SurfaceStack(views: [badgeIcon, badge])
        chip.orientation = .horizontal; chip.alignment = .centerY; chip.spacing = 5
        chip.edgeInsets = NSEdgeInsets(top: 7, left: 10, bottom: 7, right: 10)
        chip.wantsLayer = true; chip.layer?.cornerRadius = 13
        chip.fill = adaptive(.white, .controlBackgroundColor)
        let header = NSStackView(views: [logo, brand, spacer, chip])
        header.spacing = 10
        header.orientation = .horizontal; header.alignment = .centerY
        header.widthAnchor.constraint(equalToConstant: contentWidth).isActive = true
        if standalonePreview {
            stack.addArrangedSubview(header)
            stack.addArrangedSubview(label("에이전트가 여러분 대신 Mac 앱을 사용합니다.",
                                           size: 14, color: mutedText, width: contentWidth))
            stack.setCustomSpacing(14, after: stack.arrangedSubviews.last!)
        }
        refreshButton = NSButton(title: "상태 새로고침", target: self, action: #selector(refreshAll))
        refreshButton.bezelStyle = .rounded; refreshButton.controlSize = .small
        permissionDetailsButton = NSButton(title: "상세 보기", target: self, action: #selector(togglePermissionDetails))
        permissionDetailsButton.bezelStyle = .rounded; permissionDetailsButton.controlSize = .small
        permissionDetailsButton.setAccessibilityIdentifier("haejo.permission-details")
        let permissionHeader = NSStackView(views: [permissionTitle, NSView(), permissionDetailsButton, refreshButton])
        permissionHeader.orientation = .horizontal; permissionHeader.alignment = .centerY
        permissionHeader.widthAnchor.constraint(equalToConstant: contentWidth).isActive = true
        stack.addArrangedSubview(permissionHeader)
        rows = Permission.allCases.map { permission in
            let row = PermissionRow(permission, target: self, selector: #selector(turnOn(_:)))
            row.showApp(appFor(permission))
            return row
        }
        for row in rows where row.permission == .control { stack.addArrangedSubview(row) }
        stack.addArrangedSubview(status)
        stack.setCustomSpacing(12, after: status)
        desktopStatus.setAccessibilityIdentifier("haejo.permissions.desktop-session")
        stack.addArrangedSubview(desktopStatus)
        let connect = CoralButton(title: "에이전트에 연결", target: self, action: #selector(connect))
        connect.isEnabled = false
        connectButton = connect
        let connectionHeader = NSStackView(views: [label("에이전트 연결", size: 15, weight: .semibold), NSView(), connectButton])
        connectionHeader.orientation = .horizontal; connectionHeader.alignment = .centerY
        connectionHeader.widthAnchor.constraint(equalToConstant: contentWidth - 32).isActive = true
        let connection = SurfaceStack(views: [connectionHeader, connectionInfo,
            scopeInfo, message])
        connection.orientation = .vertical; connection.alignment = .leading; connection.spacing = 8
        connection.edgeInsets = NSEdgeInsets(top: 12, left: 16, bottom: 12, right: 16)
        connection.wantsLayer = true; connection.layer?.cornerRadius = 12
        connection.layer?.borderWidth = 1
        connection.fill = .controlBackgroundColor
        connection.widthAnchor.constraint(equalToConstant: contentWidth).isActive = true
        stack.addArrangedSubview(connection)
        stack.setCustomSpacing(12, after: connection)
        connectionSection = connection
        exampleButton = NSButton(title: "첫 요청 복사", target: self, action: #selector(copyFirstRequest))
        exampleButton.bezelStyle = .rounded
        exampleButton.setAccessibilityIdentifier("haejo.copy-first-request")
        agentGuideButton = NSButton(title: "에이전트 설치 안내", target: self, action: #selector(openAgentGuide))
        agentGuideButton.bezelStyle = .rounded
        agentGuideButton.setAccessibilityIdentifier("haejo.agent-install-guide")
        agentGuideButton.setAccessibilityLabel("Claude Code·Codex 설치 안내 열기")
        allowFirstTaskAppButton = CoralButton(title: "TextEdit 허용", target: self, action: #selector(openControlSettings))
        allowFirstTaskAppButton.setAccessibilityIdentifier("haejo.allow-first-task-app")
        allowFirstTaskAppButton.setAccessibilityLabel("TextEdit를 허용할 시스템 설정 열기")
        let firstRunHeader = NSStackView(views: [firstRunTitle, NSView(), agentGuideButton, exampleButton])
        firstRunHeader.orientation = .horizontal; firstRunHeader.alignment = .centerY
        firstRunHeader.widthAnchor.constraint(equalToConstant: contentWidth - 32).isActive = true
        agentPicker = NSPopUpButton(frame: .zero, pullsDown: false)
        agentPicker.setAccessibilityIdentifier("haejo.first-run-agent")
        agentPicker.setAccessibilityLabel("첫 작업을 실행할 에이전트")
        startFirstRunButton = CoralButton(title: "첫 작업 시작", target: self, action: #selector(startFirstRun))
        startFirstRunButton.setAccessibilityIdentifier("haejo.start-first-run")
        askFirstButton = NSButton(title: "먼저 물어보기로 시작", target: self, action: #selector(startWithAskFirst))
        askFirstButton.bezelStyle = .rounded
        askFirstButton.setAccessibilityIdentifier("haejo.start-ask-first")
        let startRow = NSStackView(views: [allowFirstTaskAppButton, agentPicker, startFirstRunButton, askFirstButton, NSView()])
        startRow.orientation = .horizontal; startRow.alignment = .centerY; startRow.spacing = 10
        startRow.widthAnchor.constraint(equalToConstant: contentWidth - 32).isActive = true
        let launchControls = NSStackView(views: [startRow,
            label("새 터미널에서 실행 · 최초 신뢰·로그인 확인과 계정 사용량이 적용됩니다.", size: 11, color: mutedText, width: contentWidth - 32)])
        launchControls.orientation = .vertical
        launchControls.alignment = .leading
        launchControls.spacing = 8
        firstRunLaunchControls = launchControls
        let firstRun = SurfaceStack(views: [firstRunHeader, firstRunHint, launchControls])
        firstRun.orientation = .vertical; firstRun.alignment = .leading; firstRun.spacing = 10
        firstRun.edgeInsets = NSEdgeInsets(top: 12, left: 16, bottom: 12, right: 16)
        firstRun.wantsLayer = true; firstRun.layer?.cornerRadius = 12
        firstRun.fill = .controlBackgroundColor
        firstRun.widthAnchor.constraint(equalToConstant: contentWidth).isActive = true
        stack.addArrangedSubview(firstRun)
        stack.setCustomSpacing(18, after: firstRun)
        firstRunSection = firstRun
        for row in rows where row.permission == .screen { stack.addArrangedSubview(row) }
        stack.addArrangedSubview(screenStatus)
        refreshFirstRunAgents()
        render()
        stack.layoutSubtreeIfNeeded()
        let size = stack.fittingSize
        stack.setFrameSize(size)
        if standalonePreview {
            let preview = NSWindow(contentRect: NSRect(x: 0, y: 0, width: mainWidth, height: 520),
                                   styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
            preview.delegate = self
            preview.isReleasedWhenClosed = false
            preview.contentView = scroll
            let available = (NSScreen.main?.visibleFrame.height ?? 840) - 80
            preview.setContentSize(NSSize(width: mainWidth, height: min(size.height, min(520, available))))
            window = preview
        }
        scroll.contentView.scroll(to: .zero)
    }

    func render() {
        let controlReady = known && state.ready
        let setupComplete = controlReady && connection == .current
        let desktop = readDesktopSession()
        lastDesktopSession = desktop
        let basicReady = setupComplete && desktop == .available
        let firstRunReady = basicReady && !checkInFlight && !installing
        if !installing {
            switch connection {
            case .current:
                connectButton.title = "연결 완료"
                // With neither installed, the first-task card says so right below.
                connectionInfo.stringValue = detectedAgents.isEmpty
                    ? "Claude Code · Codex에서 쓸 명령과 스킬을 준비했어요. 설치하면 바로 연결됩니다."
                    : "Claude Code · Codex 연결 완료"
            case .other:
                connectButton.title = "이 버전으로 연결"
                connectionInfo.stringValue = "다른 경로의 Haejo 명령·스킬이 연결되어 있어요. 이 앱의 연결로 바꿀 수 있습니다."
            case .missing:
                connectButton.title = "에이전트에 연결"
                connectionInfo.stringValue = "Claude Code · Codex에서 쓸 명령과 스킬을 연결하세요."
            case .conflict:
                connectButton.title = "충돌 위치 보기"
                connectionInfo.stringValue = "명령 또는 스킬 위치에 다른 파일이 있어요. 기존 파일을 보호하고 있습니다."
            }
        }
        // A locked or absent screen session blocks every GUI run. Before setup
        // completes it gets its own line; afterwards the first-task hint says it.
        desktopStatus.stringValue = controlReady && !setupComplete ? (desktop.blocker ?? "") : ""
        desktopStatus.isHidden = desktopStatus.stringValue.isEmpty
        firstRunLaunchControls.isHidden = detectedAgents.isEmpty
        // Haejo does nothing without an agent, so say so before the permissions too.
        agentGuideButton?.isHidden = !detectedAgents.isEmpty
        // A grant for a different app is not readiness for the first task.
        // Ask First and a missing TextEdit entry share the same receipt.
        let needsTextEdit = basicReady && state.firstTaskAppRefused && !detectedAgents.isEmpty
        allowFirstTaskAppButton?.isHidden = !needsTextEdit
        askFirstButton?.isHidden = !needsTextEdit
        startFirstRunButton?.isHidden = needsTextEdit
        if checkInFlight {
            firstRunHint.stringValue = "Mac 권한을 확인하는 중이에요."
        } else if installing {
            firstRunHint.stringValue = "에이전트에 명령과 스킬을 연결하는 중이에요."
        } else if !known {
            firstRunHint.stringValue = "위의 ‘상태 새로고침’으로 앱 조작 권한을 확인해 주세요."
        } else if !controlReady {
            firstRunHint.stringValue = "위의 앱 조작 권한을 허용하면 시작할 수 있어요."
        } else if connection != .current {
            firstRunHint.stringValue = "위의 ‘\(connectButton.title)’을 눌러 주세요."
        } else if let blocker = desktop.blocker {
            firstRunHint.stringValue = blocker
        } else if detectedAgents.isEmpty {
            firstRunHint.stringValue = "Claude Code나 Codex를 찾지 못했어요. 쓰고 있다면 첫 요청을 복사해 새 대화에 붙여넣고, 없다면 둘 중 하나를 먼저 설치하세요."
        } else {
            firstRunHint.stringValue = state.firstTaskHint
        }
        let launch = firstRunLaunch
        if firstRunReady && !detectedAgents.isEmpty {
            switch launch {
            case .opening: firstRunHint.stringValue = "터미널에 첫 작업을 전달하는 중이에요."
            case .handedOff: firstRunHint.stringValue = "에이전트에 전달했어요. 터미널에서 진행 상황을 확인하세요."
            case .idle: break
            }
        }
        let canStart = firstRunReady && !detectedAgents.isEmpty && !startingFirstRun && launch == .idle
        startFirstRunButton?.isEnabled = canStart && !needsTextEdit
        askFirstButton?.isEnabled = canStart && needsTextEdit
        allowFirstTaskAppButton?.isEnabled = firstRunReady && needsTextEdit && !startingFirstRun
        let compactControl = controlReady && !permissionDetails && watch?.permission != .control
        permissionTitle.stringValue = controlReady ? "앱 조작 권한 · 허용됨" : "앱 조작 권한"
        permissionDetailsButton?.isHidden = !controlReady
        permissionDetailsButton?.title = permissionDetails ? "접기" : "상세 보기"
        for row in rows {
            row.isHidden = row.permission == .control && compactControl
            let look: PermissionRow.Look
            if state.granted(row.permission) { look = .granted }
            else if watch?.permission == row.permission { look = .waiting }
            else if !known { look = .unknown }
            else { look = row.permission == .control ? .current : .needed }
            row.show(look)
        }
        if controlReady && message.stringValue == Self.connectedBeforeGrant { message.stringValue = "" }
        if let failure = shownConnectionFailure, failure.connection != connection {
            if message.stringValue == failure.text { message.stringValue = "" }
            shownConnectionFailure = nil
        }
        message.isHidden = message.stringValue.isEmpty
        connectButton.isEnabled = !checkInFlight && !installing && connection != .current
        refreshButton.isEnabled = !checkInFlight && !installing
        if !known {
            badge.stringValue = !checkInFlight && notice != nil ? "권한 확인 실패" : "권한 확인 중"
        } else if needsTextEdit {
            badge.stringValue = "TextEdit 권한 확인 필요"
        } else if basicReady {
            badge.stringValue = "기본 작업 준비 완료"
        } else if setupComplete {
            badge.stringValue = desktop == .locked ? "화면 잠김 · 작업 대기" : "화면 세션 확인 필요"
        } else {
            badge.stringValue = controlReady ? "에이전트 연결 필요" : "앱 조작 권한 필요"
        }
        let showReady = basicReady && !needsTextEdit
        badgeIcon.image = symbol(showReady ? "checkmark.circle.fill" : "circle", showReady ? .systemGreen : mutedText, size: 13)
        badge.textColor = showReady ? successText : mutedText
        let scope = ProcessInfo.processInfo.environment
        let custom = ["HAEJO_BIN_DIR", "CLAUDE_CONFIG_DIR", "CODEX_HOME"].contains { !(scope[$0] ?? "").isEmpty }
        scopeInfo.isHidden = !(custom && (connection == .missing || connection == .other))
        connectButton.isHidden = connection == .current && !installing
        statusMenuTitle?.title = "Haejo · " + badge.stringValue
        statusItem?.button?.toolTip = "Haejo · " + badge.stringValue
        updateRuntimeMenu()
        activityCenter?.updateStatus(badge.stringValue)
        if let notice {
            status.stringValue = notice
        } else if !known {
            status.stringValue = "권한 상태를 확인하고 있어요…"
        } else if watch?.permission == .control {
            status.stringValue = "앱 조작 권한이 켜지면 자동으로 확인합니다."
        } else if connection == .other && !controlReady {
            status.stringValue = "이전 설치의 권한을 다시 확인하세요. ‘설정 열기’에서 표시된 앱을 추가하거나 켜 주세요."
        } else {
            status.stringValue = ""
        }
        status.isHidden = status.stringValue.isEmpty
        screenStatus.stringValue = watch?.permission == .screen ? "화면 캡처 권한이 켜지면 자동으로 확인합니다." : ""
        screenStatus.isHidden = screenStatus.stringValue.isEmpty
        // State changes can wrap labels or hide actions. Keep the document size
        // current without resizing the user's window or losing their scroll position.
        if let stack = contentStack, let scroll = scrollView {
            let offset = scroll.contentView.bounds.origin.y
            stack.layoutSubtreeIfNeeded()
            stack.setFrameSize(stack.fittingSize)
            scroll.contentView.scroll(to: NSPoint(x: 0, y: min(offset, max(0, stack.frame.height - scroll.contentSize.height))))
            scroll.reflectScrolledClipView(scroll.contentView)
        }
    }

    @objc func togglePermissionDetails() { permissionDetails.toggle(); render() }

    // MARK: turning a permission on

    func refreshConnection() {
        guard !installing else { return }
        connection = agentConnection(root: root, home: FileManager.default.homeDirectoryForCurrentUser,
                                     environment: ProcessInfo.processInfo.environment)
        if agentPicker != nil { refreshFirstRunAgents() }
    }
    func refreshFirstRunAgents() {
        let previous = agentPicker.titleOfSelectedItem
        detectedAgents = firstRunAgents(home: FileManager.default.homeDirectoryForCurrentUser,
                                       environment: ProcessInfo.processInfo.environment)
        agentPicker.removeAllItems()
        agentPicker.addItems(withTitles: detectedAgents.map { $0.name })
        // Keep the previous choice when it is still installed; otherwise the
        // first agent, so a start is never a silent no-op.
        if let previous, agentPicker.indexOfItem(withTitle: previous) >= 0 {
            agentPicker.selectItem(withTitle: previous)
        } else if !detectedAgents.isEmpty {
            agentPicker.selectItem(at: 0)
        }
        agentPicker.isHidden = detectedAgents.count < 2
        startFirstRunButton.title = detectedAgents.count == 1 ? "\(detectedAgents[0].name)로 시작" : "첫 작업 시작"
    }
    @objc func startFirstRun() {
        guard !state.firstTaskAppRefused else { return }
        launchFirstRun()
    }
    @objc func startWithAskFirst() {
        guard state.firstTaskAppRefused, !detectedAgents.isEmpty else { return }
        launchFirstRun()
    }
    private func launchFirstRun() {
        guard known && state.ready && connection == .current && !checkInFlight && !installing && !startingFirstRun
              && firstRunLaunch == .idle else { return }
        guard readDesktopSession() == .available else { render(); return }
        let selected = agentPicker.titleOfSelectedItem
        refreshFirstRunAgents()
        guard let agent = detectedAgents.first(where: { $0.name == selected }) ?? (detectedAgents.count == 1 ? detectedAgents.first : nil) else {
            message.stringValue = detectedAgents.isEmpty
                ? "설치된 에이전트를 찾지 못했어요. ‘첫 요청 복사’를 사용해 주세요."
                : "선택했던 에이전트를 찾지 못했어요. 목록에서 다시 고른 뒤 시작해 주세요."
            render(); return
        }
        let fm = FileManager.default
        let directory = fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Haejo/First Run", isDirectory: true)
        let command = directory.appendingPathComponent("haejo-first-run-\(UUID().uuidString).command")
        do {
            try fm.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try Data(firstRunCommand(agent: agent, prompt: firstRequest, directory: directory).utf8).write(to: command, options: .withoutOverwriting)
            try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: command.path)
        } catch {
            try? fm.removeItem(at: command)
            message.stringValue = "첫 작업을 열지 못했어요. ‘첫 요청 복사’를 사용해 주세요."; render(); return
        }
        startingFirstRun = true; render()
        let config = NSWorkspace.OpenConfiguration(); config.activates = true
        NSWorkspace.shared.open([command], withApplicationAt: URL(fileURLWithPath: "/System/Applications/Utilities/Terminal.app"), configuration: config) { [weak self] _, error in
            DispatchQueue.main.async {
                guard let self else { return }
                self.startingFirstRun = false
                self.message.stringValue = error == nil
                    ? "\(agent.name)의 새 터미널 세션을 열었습니다. 로그인·승인 요청이 있다면 터미널에서 진행하세요."
                    : "터미널을 열지 못했어요. ‘첫 요청 복사’를 사용해 주세요."
                if error != nil {
                    try? fm.removeItem(at: command)
                } else {
                    self.firstRunStartedAt = Date(); self.firstRunLauncher = command
                    self.firstRunTimer?.invalidate()
                    self.firstRunTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                        self?.tickFirstRun()
                    }
                }
                self.render()
            }
        }
    }
    /// Ends the hold. A launcher Terminal never ran is removed so it cannot
    /// start a second session later; the person can simply start again.
    func tickFirstRun() {
        guard firstRunLaunch == .idle else { render(); return }
        let launcher = firstRunLauncher
        let exists = launcher.map { FileManager.default.fileExists(atPath: $0.path) } ?? false
        firstRunTimer?.invalidate(); firstRunTimer = nil
        firstRunStartedAt = nil; firstRunLauncher = nil
        if exists, let launcher {
            try? FileManager.default.removeItem(at: launcher)
            message.stringValue = "터미널에서 시작되지 않았다면 다시 시작하거나 ‘첫 요청 복사’를 사용해 주세요."
        }
        render()
    }
    @objc func refreshAll() { refreshConnection(); check() }
    let agentGuideURL = URL(string: "https://github.com/Open330/haejo/blob/main/docs/installation.md#agent-setup")!
    @objc func openAgentGuide() {
        // Back in Haejo, the agents are looked up again (applicationDidBecomeActive).
        if !NSWorkspace.shared.open(agentGuideURL) {
            message.stringValue = "설치 안내를 열지 못했어요. 브라우저에서 \(agentGuideURL.absoluteString)을 열어 주세요."; render()
        }
    }
    /// The helper already holds the grant, so there is no switch to wait for:
    /// coming back to Haejo reads the state again (applicationDidBecomeActive).
    @objc func openControlSettings() {
        if !NSWorkspace.shared.open(Permission.control.settingsURL) { notice = settingsWaitHint; render() }
    }
    @objc func copyFirstRequest() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(firstRequest, forType: .string)
        exampleButton.title = "복사했어요"
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.exampleButton.title = "첫 요청 복사" }
    }

    @objc func turnOn(_ sender: NSButton) {
        guard let row = rows.first(where: { $0.action === sender }) else { return }
        guard FileManager.default.fileExists(atPath: helper.path) else {
            notice = "권한용 앱을 찾지 못했어요. Haejo.app 전체를 Applications 폴더로 다시 옮긴 뒤 열어 주세요."; render(); return
        }
        let permission = row.permission
        notice = nil
        panel.orderOut(nil)
        settingsAnchorID = nil
        settingsWindowSeen = false
        guideMovedByPerson = false
        if !NSWorkspace.shared.open(permission.settingsURL) { notice = settingsWaitHint }
        panel.show(for: permission, app: appFor(permission), perApp: perAppControl)
        permissionGuideID = UUID()
        watch = PermissionWatch(permission: permission, started: Date())
        // macOS may quit the app whose screen capture switch changes.
        if permission == .screen { resumeDisarmID = nil; resume.arm(pid: getpid(), app: setupApp) }
        render()
        placeTimer?.invalidate()
        // Configure offscreen, then show only after the Settings main window exists.
        placeTimer = Timer.scheduledTimer(withTimeInterval: 0.15, repeats: true) { [weak self] _ in self?.placeAccessory() }
        startWatchTimer()
    }

    func startWatchTimer() {
        watchTimer?.invalidate()
        watchTimer = Timer.scheduledTimer(withTimeInterval: PermissionWatch.interval, repeats: true) { [weak self] _ in
            guard let self, var watch = self.watch else { return }
            let dialogOpen = self.perAppControl && watch.permission == .control && self.settingsDialogOpen()
            // The time limit is for a forgotten setup, not for someone still at it.
            if dialogOpen || self.settingsInFront() { watch.used(at: Date()); self.watch = watch }
            // What the person did last in the sheet counts: when it closes, look
            // once more before saying it was allowed or that time ran out.
            if dialogOpen { self.sheetWasOpen = true }
            else if self.sheetWasOpen {
                if !self.checkInFlight { self.sheetWasOpen = false; self.check() }
                return
            }
            if watch.shouldContinue(at: Date(), state: self.state) { self.check() }
            else if self.state.granted(watch.permission), self.holdForSheet(watch) { return }
            else if self.checkInFlight { return }  // its own deadline is 10 s
            else { self.endWatch(granted: self.state.granted(watch.permission)) }
        }
    }

    /// Coming back early would cover the sheet the person is still working in.
    /// If they opened Haejo themselves, there is nothing to wait for.
    func holdForSheet(_ watch: PermissionWatch) -> Bool {
        guard !NSApp.isActive, watch.shouldHold(perApp: perAppControl, dialogOpen: settingsDialogOpen()) else { return false }
        panel.showGrantedInSheet()
        return true
    }

    /// Read afresh: the guide stops tracking while another app is in front,
    /// and Settings may have quit since.
    func settingsDialogOpen() -> Bool {
        _ = settingsWindowFrame()
        return !settingsDialogFrames.isEmpty
    }

    func settingsInFront() -> Bool {
        NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.apple.systempreferences"
    }

    func placeAccessory() {
        guard permissionGuideID != nil else { return }
        // Authentication agents and other apps take precedence over our guide.
        guard settingsInFront() else {
            panel.orderOut(nil)
            return
        }
        guard let settings = settingsWindowFrame() else {
            panel.orderOut(nil)
            if !settingsWindowSeen, let watch, Date().timeIntervalSince(watch.started) >= 3, notice == nil {
                notice = settingsWaitHint; render()
            }
            return
        }
        settingsWindowSeen = true
        if notice == settingsWaitHint { notice = nil; render() }
        let screen = NSScreen.screens.first(where: { $0.frame.intersects(settings) })?.visibleFrame
            ?? NSScreen.main?.visibleFrame ?? settings
        if !guideMovedByPerson {
            panel.setFrameOrigin(accessoryOrigin(settings: settings, panel: panel.frame.size, screen: screen,
                                                  dialogs: settingsDialogFrames))
        }
        panel.pointTowardSettings(settings)
        if guideCovers(panel.frame, dialogs: settingsDialogFrames) { panel.orderOut(nil); return }
        if !panel.isVisible { panel.orderFrontRegardless() }
    }

    /// System Settings' stable full-size window, ignoring authentication dialogs.
    /// Bounds and
    /// owner need no Screen Recording grant; window titles would.
    func settingsWindowFrame() -> CGRect? {
        settingsDialogFrames = []
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.systempreferences").first,
              let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]],
              let primary = NSScreen.screens.first?.frame.height else { return nil }
        let candidates: [SettingsWindowCandidate] = list.compactMap { entry in
            guard (entry[kCGWindowOwnerPID as String] as? pid_t) == app.processIdentifier,
                  let layer = entry[kCGWindowLayer as String] as? Int, settingsWindowLayers.contains(layer),
                  let number = entry[kCGWindowNumber as String] as? UInt32,
                  let bounds = entry[kCGWindowBounds as String] as? NSDictionary,
                  let rect = CGRect(dictionaryRepresentation: bounds) else { return nil }
            return SettingsWindowCandidate(id: number, bounds: rect, layer: layer)
        }
        guard let selected = settingsMainWindow(candidates, anchoredID: settingsAnchorID) else { return nil }
        settingsAnchorID = selected.id
        settingsDialogFrames = settingsDialogs(candidates, main: selected.id)
            .map { cocoaRect(fromWindowList: $0, primaryHeight: primary) }
        return cocoaRect(fromWindowList: selected.bounds, primaryHeight: primary)
    }

    /// Closing either setup surface cancels the guide's intent to appear.
    /// A pending read-only receipt may finish, but it cannot reopen this panel.
    func dismissPermissionGuide() {
        permissionGuideID = nil
        watchTimer?.invalidate(); watchTimer = nil; watch = nil
        placeTimer?.invalidate(); placeTimer = nil
        settingsAnchorID = nil; settingsWindowSeen = false; settingsDialogFrames = []; sheetWasOpen = false
        panel.orderOut(nil)
    }

    func endWatch(granted: Bool) {
        let finished = watch
        dismissPermissionGuide()
        if !granted {
            resume.disarm(pid: getpid())
            if let finished {
                notice = "\(finished.permission.title) 권한 확인 시간이 지났어요. ‘설정 열기’를 눌러 다시 진행하세요."
            }
        }
        render()
        guard granted, let finished else { return }
        // "Quit & Reopen" can still follow a screen capture grant for a while.
        let disarmID = UUID(); resumeDisarmID = disarmID
        DispatchQueue.main.asyncAfter(deadline: .now() + 60) { [weak self] in
            guard let self, self.resumeDisarmID == disarmID else { return }
            self.resume.disarm(pid: getpid())
        }
        // Finish the watch quietly if the person moved to another page.
        if activityCenter?.isShowingPermissions != false, window?.isMiniaturized != true {
            returnToSetup(after: finished.permission)
        }
    }

    /// The person pressed ‘설정 열기’ here and is waiting for the switch to
    /// register, so the grant brings setup back in front of System Settings,
    /// at the step that comes next. Only a finished watch calls this.
    func returnToSetup(after permission: Permission) {
        window.contentView?.layoutSubtreeIfNeeded()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        let next = permission == .screen ? rows.first { $0.permission == .screen }
            : connection == .current ? firstRunSection : connectionSection
        guard let next else { return }
        next.scrollToVisible(next.bounds)
        scrollView.reflectScrolledClipView(scrollView.contentView)
    }

    // MARK: reading the helper's receipt

    /// One read-only receipt from the helper's own LaunchServices launch.
    /// Never asks a shared interpreter, and never two checks at once.
    func check() {
        guard !checkInFlight else { return }
        guard FileManager.default.fileExists(atPath: helper.path) else {
            known = state.refresh(nil, expected: "open330.haejo.helper")
            notice = "권한용 앱을 찾지 못했어요. Haejo.app 전체를 Applications 폴더로 다시 옮긴 뒤 열어 주세요."
            render(); return
        }
        checkInFlight = true
        render()
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("haejo-setup-" + UUID().uuidString)
        do { try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                                     attributes: [.posixPermissions: 0o700]) }
        catch {
            checkInFlight = false; known = state.refresh(nil, expected: "open330.haejo.helper")
            notice = "권한을 확인할 임시 파일을 만들지 못했어요. Mac의 저장 공간을 확인하고 Haejo를 다시 열어 주세요."
            render(); return
        }
        reportDirectory = directory
        let file = directory.appendingPathComponent("permission.json")
        let config = NSWorkspace.OpenConfiguration()
        config.activates = false; config.createsNewApplicationInstance = true
        config.arguments = ["--screen-capture-preflight", file.path]
        let deadline = Date().addingTimeInterval(10)
        NSWorkspace.shared.openApplication(at: helper, configuration: config) { _, error in
            if error != nil { DispatchQueue.main.async { self.finishCheck(nil, directory) } }
        }
        pollTimer = Timer.scheduledTimer(withTimeInterval: 0.15, repeats: true) { [weak self] _ in
            guard let self, self.reportDirectory == directory else { return }
            if let data = try? Data(contentsOf: file), !data.isEmpty { self.finishCheck(data, directory) }
            else if Date() >= deadline { self.finishCheck(nil, directory) }
        }
    }

    func finishCheck(_ data: Data?, _ directory: URL) {
        guard reportDirectory == directory else { return }
        pollTimer?.invalidate(); pollTimer = nil
        try? FileManager.default.removeItem(at: directory); reportDirectory = nil
        checkInFlight = false
        known = state.refresh(data, expected: "open330.haejo.helper")
        notice = known ? nil : "권한 상태를 확인하지 못했어요. ‘상태 새로고침’을 눌러 다시 확인하세요. 계속 실패하면 Haejo를 닫고 다시 열어 주세요."
        if let watching = watch, state.granted(watching.permission) {
            if holdForSheet(watching) { render() } else { endWatch(granted: true) }
            return
        }
        render()
    }

    // MARK: connecting the agent

    @objc func connect() {
        if connection == .conflict {
            let paths = agentConnectionReport(root: root, home: FileManager.default.homeDirectoryForCurrentUser,
                                             environment: ProcessInfo.processInfo.environment).filter { $0.1 == .conflict }.map { $0.0.path }.joined(separator: "\n")
            let alert = NSAlert()
            alert.messageText = "기존 파일을 보호하고 있어요"
            alert.informativeText = "연결과 겹치는 파일이 있는 위치입니다. 정상 연결은 이 목록에 표시하지 않습니다. 파일의 용도를 확인하고, 보관이 필요한 파일은 먼저 직접 백업하세요. 정리를 마치면 ‘상태 새로고침’을 누르세요.\n\n" + paths
            alert.addButton(withTitle: "닫기")
            alert.beginSheetModal(for: window)
            return
        }
        guard !checkInFlight && !installing else { return }
        installConnection(automatic: false)
    }

    /// Names the place to fix; the installer's own output is not shown.
    func connectionFailure() -> String {
        if connection == .conflict { return "기존 파일과 겹쳐 연결을 끝내지 못했어요. ‘충돌 위치 보기’에서 위치를 확인해 주세요." }
        let home = FileManager.default.homeDirectoryForCurrentUser
        return agentConnectionBlocker(home: home, environment: ProcessInfo.processInfo.environment)?.text(home: home)
            ?? "연결을 끝내지 못했어요. 다시 연결해 보고, 계속 실패하면 Haejo를 닫고 다시 열어 주세요."
    }

    static let connectedBeforeGrant = "Claude Code·Codex에 연결했어요. 권한을 켜면 바로 작업할 수 있어요."

    func installConnection(automatic: Bool) {
        guard !installing else { return }
        installing = true; connectButton.title = "연결 중…"
        connectButton.isEnabled = false; message.stringValue = "명령과 스킬을 연결하고 있어요…"
        render()
        let script = root.appendingPathComponent("skill/install.sh")
        DispatchQueue.global().async {
            let process = Process(); process.executableURL = URL(fileURLWithPath: "/bin/bash")
            process.arguments = [script.path]
            process.standardOutput = FileHandle.nullDevice; process.standardError = FileHandle.nullDevice
            var ok = false
            do { try process.run(); process.waitUntilExit(); ok = process.terminationStatus == 0 } catch {}
            DispatchQueue.main.async {
                self.installing = false; self.refreshConnection()
                self.shownConnectionFailure = nil
                if automatic && ok && self.connection == .current {
                    self.message.stringValue = self.detectedAgents.isEmpty ? "" : Self.connectedBeforeGrant
                } else {
                    let connected = ok && self.connection == .current
                    self.message.stringValue = connected
                        ? "연결했어요. Claude Code나 Codex에서 새 대화를 열고 맡길 일을 말한 뒤 ‘해줘’라고 요청하세요."
                        : self.connectionFailure()
                    if !connected { self.shownConnectionFailure = (self.message.stringValue, self.connection) }
                }
                self.render()
            }
        }
    }

    // The GUI is a settings surface. Automation helpers belong to their CLI
    // launcher, never to this window or this menu bar item's lifetime.
    func installMenus() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "Haejo 정보", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        let open = appMenu.addItem(withTitle: "Haejo 열기", action: #selector(reopen), keyEquivalent: "0")
        open.target = self
        appMenu.addItem(.separator())
        let preferences = appMenu.addItem(withTitle: "설정…", action: #selector(showPreferences), keyEquivalent: ",")
        preferences.target = self
        appMenu.addItem(withTitle: "Haejo 종료", action: #selector(quit), keyEquivalent: "q").target = self
        // Standard editing commands reach the focused text field (typed requests,
        // search, settings); nothing here acts on its own.
        let editItem = NSMenuItem(); main.addItem(editItem)
        let editMenu = NSMenu(title: "편집"); editItem.submenu = editMenu
        editMenu.addItem(withTitle: "실행 취소", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "실행 복귀", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "오려두기", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "복사하기", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "붙여넣기", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "전체 선택", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let windowItem = NSMenuItem(); main.addItem(windowItem)
        let windowMenu = NSMenu(title: "윈도우"); windowItem.submenu = windowMenu
        windowMenu.addItem(withTitle: "최소화", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "확대/축소", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        let close = windowMenu.addItem(withTitle: "창 닫기", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        close.target = nil
        windowMenu.addItem(.separator())
        windowMenu.addItem(withTitle: "Haejo 열기", action: #selector(reopen), keyEquivalent: "").target = self
        NSApp.mainMenu = main
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        let template = Bundle.main.url(forResource: "haejo-menu-template", withExtension: "svg")
        item.button?.image = template.flatMap { NSImage(contentsOf: $0) }
            ?? NSImage(systemSymbolName: "sun.horizon", accessibilityDescription: "Haejo")
        item.button?.image?.size = NSSize(width: 18, height: 18)
        item.button?.image?.isTemplate = true
        item.button?.setAccessibilityLabel("Haejo")
        let menu = NSMenu()
        menu.autoenablesItems = false
        statusMenuTitle = menu.addItem(withTitle: "Haejo 설정 · " + badge.stringValue, action: nil, keyEquivalent: "")
        menu.addItem(.separator())
        statusMenuTitle?.isEnabled = false
        runtimeMenuTitle = menu.addItem(withTitle:"진행 중인 작업 없음", action:nil, keyEquivalent:"")
        runtimeMenuTitle?.isEnabled = false
        runtimeStop = menu.addItem(withTitle:"현재 작업 중단", action:#selector(stopRuntime), keyEquivalent:"")
        runtimeStop?.target = self
        menu.addItem(.separator())
#if HAEJO_LIVE
        let live = menu.addItem(withTitle: "Haejo 라이브…", action: #selector(showLive), keyEquivalent: "")
        live.target = self
        if !LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) {
            // The launcher accepts Live only from the installed app; say so instead of failing later.
            live.title = "Haejo 라이브… (설치된 Haejo 앱 전용)"
            live.isEnabled = false
            live.toolTip = "개발용 빌드에서는 Haejo 라이브를 쓸 수 없어요."
        }
        // Speaks to a coding agent: no target window, accessibility or local grammar.
        let agent = menu.addItem(withTitle: "에이전트에 말하기…", action: #selector(showAgent), keyEquivalent: "")
        agent.target = self
        if !LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) {
            agent.title = "에이전트에 말하기… (설치된 Haejo 앱 전용)"
            agent.isEnabled = false
            agent.toolTip = "개발용 빌드에서는 에이전트에 말하기를 쓸 수 없어요."
        }
        // The window menu's way back to the Live home and to the agent panel:
        // installed app only (main-menu items auto-enable, so dev builds get none).
        if LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) {
            windowMenu.addItem(.separator())
            windowMenu.addItem(withTitle: "라이브 홈", action: #selector(showLiveHome), keyEquivalent: "").target = self
            windowMenu.addItem(withTitle: "에이전트에 말하기", action: #selector(showAgent), keyEquivalent: "").target = self
        }
#endif
        let show = menu.addItem(withTitle: "Haejo 열기", action: #selector(reopen), keyEquivalent: "")
        show.target = self
        let logs = menu.addItem(withTitle: "실행 기록 보기", action: #selector(showAccessLogs), keyEquivalent: "")
        logs.target = self
        let flows = menu.addItem(withTitle: "저장된 Flow", action: #selector(showFlows), keyEquivalent: "")
        flows.target = self
        menu.addItem(withTitle: "메모리", action: #selector(showMemory), keyEquivalent: "").target = self
        let menuPreferences = menu.addItem(withTitle: "설정…", action: #selector(showPreferences), keyEquivalent: "")
        menuPreferences.target = self
        menu.addItem(withTitle: "권한·에이전트 연결", action: #selector(showSetup), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "Haejo 종료", action: #selector(quit), keyEquivalent: "").target = self
        item.menu = menu; statusItem = item
        runtimeObserver = DistributedNotificationCenter.default().addObserver(
            forName:HaejoRuntimeStatus.status,object:nil,queue:.main) { [weak self] note in
                guard let self, let info = note.userInfo, let run = HaejoRuntimeStatus.Run(info) else { return }
                if run.active { self.runtimeRuns[run.id] = (run,Date()) }
                else { self.runtimeRuns.removeValue(forKey:run.id) }
                self.updateRuntimeMenu()
            }
        DistributedNotificationCenter.default().postNotificationName(HaejoRuntimeStatus.query,
            object:nil,userInfo:nil,deliverImmediately:true)
        let timer = Timer(timeInterval:1,repeats:true) { [weak self] _ in
            guard let self else { return }
            if self.lastDesktopSession != self.readDesktopSession() { self.render() }
            else { self.updateRuntimeMenu() }
        }
        RunLoop.main.add(timer,forMode:.common)
        runtimeTimer = timer
        render()
    }
    func updateRuntimeMenu() {
        runtimeRuns = runtimeRuns.filter { Date().timeIntervalSince($0.value.1) < 4 && kill($0.value.0.pid,0) == 0 }
        let runs = runtimeRuns.values.map { $0.0 }
        let names = Array(Set(runs.map { $0.target })).sorted().joined(separator:", ")
        let live = liveBusy
        let title = runs.isEmpty ? (live ? "라이브 지시 진행 중" : "진행 중인 작업 없음") : (runs.allSatisfy { $0.stopped } ? "중단됨 · " : "작업 중 · ") + names
        runtimeMenuTitle?.title = title
        runtimeStop?.isEnabled = live || runs.contains { !$0.stopped }
        runtimeStop?.title = runs.count > 1 ? "모든 작업 중단" : "현재 작업 중단"
        statusItem?.button?.toolTip = runs.isEmpty ? "Haejo · " + badge.stringValue : title + " · Esc로 중단"
        updateRuntimeRunItems()
    }
    /// Per-run rows under the global stop: app, helper-accepted window ID and
    /// the helper's own current state, each with a stop for that run alone.
    func updateRuntimeRunItems() {
        let live = Set(runtimeRuns.keys)
        for (id,item) in runtimeRunItems where !live.contains(id) {
            item.menu?.removeItem(item); runtimeRunItems.removeValue(forKey:id)
        }
        guard let stop = runtimeStop, let menu = stop.menu else { return }
        let ordered = runtimeRuns.values.map { $0.0 }.sorted { ($0.target,$0.windowID ?? 0,$0.id) < ($1.target,$1.windowID ?? 0,$1.id) }
        var at = menu.index(of:stop) + 1
        for run in ordered {
            let item: NSMenuItem
            if let existing = runtimeRunItems[run.id] { item = existing } else {
                item = NSMenuItem(title:"",action:nil,keyEquivalent:"")
                item.indentationLevel = 1
                let sub = NSMenu(); sub.autoenablesItems = false
                let one = sub.addItem(withTitle:"이 작업 중단",action:#selector(stopRuntimeRun(_:)),keyEquivalent:"")
                one.target = self; one.representedObject = run.id
                item.submenu = sub
                runtimeRunItems[run.id] = item
            }
            if item.title != run.summary { item.title = run.summary }
            item.submenu?.items.first?.isEnabled = !run.stopped
            if item.menu == nil { menu.insertItem(item,at:at) }
            else if menu.index(of:item) != at { menu.removeItem(item); menu.insertItem(item,at:at) }
            at += 1
        }
    }
    @objc func stopRuntimeRun(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, runtimeRuns[id] != nil else { return }
        DistributedNotificationCenter.default().postNotificationName(HaejoRuntimeStatus.stop,
            object:nil,userInfo:["id":id],deliverImmediately:true)
    }
    @objc func stopRuntime() {
        updateRuntimeMenu()
        // Pending workers may not have a helper run row yet.
        DistributedNotificationCenter.default().postNotificationName(HaejoRuntimeStatus.stopAll,
            object:nil,userInfo:["schema":1,"uid":getuid()],deliverImmediately:true)
        for id in runtimeRuns.keys {
            DistributedNotificationCenter.default().postNotificationName(HaejoRuntimeStatus.stop,
                object:nil,userInfo:["id":id],deliverImmediately:true)
        }
    }
    /// Quitting from Haejo's own menu stays quit.
    @objc func quit() {
        resume.disarm(pid: getpid())
        NSApp.terminate(nil)
    }
    @objc func reopen() {
        if resume.consume(pid: getpid()) { showSetup(); return }
        if window?.isVisible == true || window?.isMiniaturized == true {
            // A visible window keeps whatever page the person is on.
            let minimized = window.isMiniaturized
            workspaceWillShow()
            window.deminiaturize(nil)
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            if minimized { homeAfterMinimize() }
        } else if connection == .current && state.granted(.control) {
            presentHome(current: true)
        } else {
            showSetup()
        }
    }
    @objc func showSetup() {
        workspaceWillShow()
        workspace().presentSettings(.permissions)
    }
    @objc func showAccessLogs() {
        workspaceWillShow()
        workspace().present()
    }
    @objc func showPreferences() { workspaceWillShow(); workspace().presentSettings(.general) }
    @objc func showFlows() { workspaceWillShow(); workspace().presentFlows() }
    @objc func showMemory() { workspaceWillShow(); workspace().presentMemory() }
#if HAEJO_LIVE
    @MainActor @objc func showLive() {
        guard let root, LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }
        // A menu or manual open is the person's newer choice: a home hand-off
        // still waiting ends, so its later poll cannot close or replace what
        // opens now. The hand-off's own finish clears its task before calling
        // here, so this never touches the pin that finish is opening with.
        if liveHandoffTask != nil { cancelLiveHandoff() }
        // One panel at a time: an agent panel recording or sending only comes
        // forward; an idle one closes so nothing starts there while Live is open.
        if let agent = agentController {
            // Not a released-speech review: this show never carries that provenance.
            agent.nextReleasedSpeech = false
            if agent.isBusy { agent.show(draft: ""); return }
            // An idle panel holding a draft, answer or countdown stays (and
            // says why) rather than closing with it; nothing of Live opens.
            if agent.keepForLiveSwitch() { return }
            agent.close()
        }
        let live = liveController ?? LiveController(root: root)
        if liveController == nil {
            // Installed before the first show, so the panel keeps the agent button's room.
            live.onAgentRequest = { [weak self] draft in self?.openAgent(draft: draft) }
            live.isAgentBusy = { [weak self] in self?.agentController?.isBusy == true }
            // The runtime handed a final to the agent (state "review"): open the
            // agent panel for review only. Nothing is sent or confirmed here.
            live.onAutomaticAgentReview = { [weak self] draft, target in
                self?.reviewWithAgent(draft: draft, target: target)
            }
            // Safari tab continuity: begun only for a valid directive in an
            // exact Safari window, ended by Live; nothing here reads or asks.
            live.onBeginWindowCheck = { [weak self] target in self?.beginTabMonitor(target) }
            live.onEndWindowCheck = { [weak self] in self?.endTabMonitor() }
        }
        liveController = live
        live.show()
    }
    /// Set while one automatic review switch is under way, so a re-entrant
    /// callback (e.g. from closing Live) cannot switch a second time.
    private var switchingToReview = false
    /// One switch from local Live to the agent panel's review, only when both
    /// panels are available and idle: a busy Live or agent panel keeps what it
    /// has and nothing is replaced. Live closes first, then the agent panel shows
    /// the draft for the person to review. Nothing here sends, confirms or
    /// records; whether the panel may offer a quick send is the panel's own
    /// decision under its consent and pin checks. This only passes, one-shot,
    /// whether Live is routing a standalone released utterance right now (read
    /// before Live closes, since it is true only during this callback).
    @MainActor func reviewWithAgent(draft: String, target: LiveTarget) {
        // The pending tab check may be claimed only inside showReview below;
        // unclaimed (any guard return, a refused or mismatched claim) it ends.
        // A re-entrant call leaves the outer switch's pending check alone.
        let outerSwitch = !switchingToReview
        defer { if outerSwitch { tabClaimOpen = false; endTabMonitor() } }
        guard !switchingToReview, LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
              let live = liveController, !live.isBusy,
              !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        if let agent = agentController, agent.isBusy { return }
        switchingToReview = true
        defer { switchingToReview = false }
        let released = live.routingReleasedSpeech
        let agent = agentController ?? wiredAgent(LiveAgentController())
        agentController = agent
        live.close()
        agent.nextReleasedSpeech = released
        tabClaimOpen = true
        agent.showReview(draft: draft, target: target)
    }

    // MARK: Safari tab continuity (one monitor per Live check)

    /// The monitor begun for Live's running check and its exact window; held
    /// here until Live ends the check or the agent review claims it once.
    private var tabMonitor: LiveSafariMonitor?
    private var tabMonitorWindow: LiveAgentWindowReference?
    /// True only while reviewWithAgent's showReview runs.
    private var tabClaimOpen = false
    /// The agent panel's claim hook, held weakly; installed by wiredAgent.
    @MainActor private lazy var tabClaim: (LiveAgentWindowReference) -> LiveAgentTabCheck? = { [weak self] reference in
        self?.claimTabCheck(reference)
    }
    /// The agent panel's preferences hook, held weakly; installed by wiredAgent.
    /// It reads activityCenter when called, so a home made after the panel still
    /// refreshes.
    @MainActor private lazy var preferencesRefresh: @MainActor () -> Void = { [weak self] in
        self?.activityCenter?.liveSettingsChanged()
    }

    /// Live began a check: a monitor starts only for an exact Safari or Safari
    /// Technology Preview window; any earlier one ends first.
    @MainActor private func beginTabMonitor(_ target: LiveTarget) {
        endTabMonitor()
        guard let root, LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
              LiveSafariMonitor.bundles.contains(target.bundle),
              let reference = LiveAgentWindowReference(target),
              reference.bundle == target.bundle, reference.pid == target.pid,
              reference.windowID == target.windowID else { return }
        let monitor = LiveSafariMonitor(root: root)
        tabMonitor = monitor
        tabMonitorWindow = reference
        monitor.begin(bundle: target.bundle, pid: target.pid, windowID: target.windowID)
    }

    /// Ends and releases the pending monitor, if any. Idempotent.
    @MainActor private func endTabMonitor() {
        let monitor = tabMonitor
        tabMonitor = nil
        tabMonitorWindow = nil
        monitor?.stop()
    }

    /// The agent panel's one claim, during reviewWithAgent's showReview only
    /// and only for the exact pending window. Ownership moves to the returned
    /// check; nil otherwise (the panel must then not treat the tab as checked).
    @MainActor private func claimTabCheck(_ reference: LiveAgentWindowReference) -> LiveAgentTabCheck? {
        guard tabClaimOpen, let monitor = tabMonitor, let pending = tabMonitorWindow,
              pending == reference else { return nil }
        tabClaimOpen = false
        tabMonitor = nil
        tabMonitorWindow = nil
        return LiveAgentTabCheck(verify: { completion in monitor.check(completion) },
                                 cancel: { monitor.stop() })
    }
    /// The one agent panel's wiring, installed once when the panel is first
    /// made from reviewWithAgent or openAgent (both already behind the Live
    /// availability guard, so nothing here exists while Live is off). The
    /// answer lookup and the bounded answer wait look nothing up on install;
    /// the panel calls them only for its own sent request, with Live and the
    /// desktop session checked before and after each read-only look, off the
    /// main actor inside the mailbox. The default-session preferences
    /// start empty (no pin, no quick questions or save) and change only by the
    /// person's own choice in the panel; automatic answers only let the panel
    /// show a reply in the foreground, never send.
    @MainActor private func wiredAgent(_ agent: LiveAgentController) -> LiveAgentController {
        if agent.lookupAnswer == nil {
            agent.lookupAnswer = { target, dispatchID in
                guard Self.answersAvailable() else { return nil }
                let answer = await LiveTendMailbox().answer(for: target, dispatchID: dispatchID)
                guard Self.answersAvailable() else { return nil }
                return answer
            }
        }
        if agent.waitForAnswer == nil {
            agent.waitForAnswer = { target, dispatchID in
                guard Self.answersAvailable() else { return nil }
                let answer = await LiveTendMailbox().waitAnswer(for: target, dispatchID: dispatchID)
                guard Self.answersAvailable() else { return nil }
                return answer
            }
        }
        if agent.windowAvailable == nil {
            agent.windowAvailable = { Self.windowStillShown($0) }
        }
        if agent.quickWindowInFront == nil {
            agent.quickWindowInFront = { reference in
                guard case .success(let current) = LiveController.currentTarget() else { return false }
                return LiveAgentWindowReference(current) == reference
            }
        }
        if agent.preferences == nil {
            agent.preferences = LiveAgentDefaults()
        }
        if agent.takeTabCheck == nil {
            agent.takeTabCheck = tabClaim
        }
        // The panel is nonactivating, so the home window never becomes key after
        // a pin or quick-send change there: tell an existing home (never made
        // here) to re-read, which it does only while its Live page is selected.
        if agent.preferencesChanged == nil {
            agent.preferencesChanged = preferencesRefresh
        }
        agent.enableAutomaticAnswers = true
        return agent
    }
    /// The automatic window block's window, checked on the send click only:
    /// that one window id is on screen, owned by the same pid, whose running
    /// app has the same bundle. Reads only the id, owner pid and on-screen
    /// flag; never a title, frame, image or list of other windows; keeps nothing.
    @MainActor private static func windowStillShown(_ reference: LiveAgentWindowReference) -> Bool {
        guard let rows = CGWindowListCopyWindowInfo([.optionIncludingWindow], reference.windowID) as? [[String: Any]],
              let row = rows.first(where: { ($0[kCGWindowNumber as String] as? NSNumber)?.uint32Value == reference.windowID }),
              (row[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == reference.pid,
              (row[kCGWindowIsOnscreen as String] as? NSNumber)?.boolValue == true,
              let app = NSRunningApplication(processIdentifier: reference.pid), !app.isTerminated,
              app.bundleIdentifier == reference.bundle else { return false }
        return true
    }
    nonisolated private static func answersAvailable() -> Bool {
        LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)
            && DesktopSession.current() == .available
    }
    @MainActor @objc func showAgent() { openAgent(draft: "") }
    /// Opens the agent panel for review only; nothing is sent from here. While
    /// local Live has work in flight, its panel comes forward instead. A visible
    /// Live panel whose words, composition or result an agent-only open could
    /// not take also only comes forward. Otherwise local Live closes (an
    /// unresolved result stays) once its words are taken, so a menu reopen
    /// keeps what was typed there.
    @MainActor func openAgent(draft: String) {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }
        // A manual open ends a waiting home hand-off first: its later poll
        // would otherwise open Live and close this panel with its draft.
        if liveHandoffTask != nil { cancelLiveHandoff() }
        if let live = liveController, live.isBusy { live.show(); return }
        // An agent-only open (menu, Live's own button with nothing to hand)
        // over a visible Live panel whose words, composition or result the
        // switch could not take: that panel stays and only comes forward (no
        // show, re-pin or activation), so nothing typed there is cleared. A
        // busy agent panel comes forward below instead; a hidden Live never holds.
        if draft.isEmpty, agentController?.isBusy != true, let live = liveController,
           live.keepForAgentSwitch() { return }
        // Any previous tab monitor ends here; only a typed screen hand-off
        // below starts a fresh one for its own re-read window.
        endTabMonitor()
        let agent = agentController ?? wiredAgent(LiveAgentController())
        agentController = agent
        // A menu or button open is never a released-speech review.
        agent.nextReleasedSpeech = false
        if agent.isBusy { agent.show(draft: ""); return }
        let handed = draft.isEmpty ? liveController?.agentHandoff() ?? "" : draft
        // Words typed in open Live for its pinned window, taken by its button or
        // this menu (never a home draft), that point at what the window shows:
        // the same review a routed final gets, with that window re-read now,
        // and a tab check of its own begun here (any older one ended above and
        // in Live). Released-speech provenance stays false, so nothing goes out
        // by itself. A changed or lost window keeps the words as a plain draft.
        if LiveAgentController.refersToScreen(handed), let live = liveController,
           let target = live.takeTypedAgentRequest(handed, menu: draft.isEmpty) {
            beginTabMonitor(target)
            reviewWithAgent(draft: handed, target: target)
            return
        }
        liveController?.close()
        agent.show(draft: handed)
    }

    // MARK: Cmd-Tab back to a home that stepped aside

    /// True from a deactivation while a home hand-off was waiting (the home
    /// ordered out, not closed or minimised) until that home is seen again, is
    /// closed, or comes back once on an explicit reactivation. Haejo stays a
    /// regular app then, so Cmd-Tab reaches it, but nothing of it would show.
    private var homeSteppedAside = false

    /// Haejo stopped being the active app. Only marks or forgets the stepped-
    /// aside home; never shows, activates or closes anything.
    func applicationDidResignActive(_ notification: Notification) {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
              let home = activityCenter?.window else { clearHomeAside(); return }
        let aside = Self.homeAsideAfterResign(wasAside: homeSteppedAside, handoffInFlight: liveHandoffTask != nil,
                                              homeVisible: home.isVisible, homeMiniaturized: home.isMiniaturized)
        guard aside else { clearHomeAside(); return }
        guard !homeSteppedAside else { return }
        homeSteppedAside = true
        // A close while away (quit, uninstall, any programmatic close) forgets
        // it at once, before workspaceClosed's deferred return to the menu bar.
        NotificationCenter.default.addObserver(self, selector: #selector(homeAsideClosed(_:)),
                                               name: NSWindow.willCloseNotification, object: home)
    }

    @objc private func homeAsideClosed(_ notification: Notification) { clearHomeAside() }

    private func clearHomeAside() {
        guard homeSteppedAside else { return }
        homeSteppedAside = false
        NotificationCenter.default.removeObserver(self, name: NSWindow.willCloseNotification, object: nil)
    }

    /// Haejo became active again (Cmd-Tab, a click on its Live panel, the menu
    /// bar). Only a home that stepped aside for a finished or cancelled hand-off
    /// comes back, once, like any regular app's window: never at launch, from
    /// the background or menu-bar mode, while minimised, hidden or modal, while
    /// a hand-off still waits (its own finish decides), during permission setup,
    /// or over a panel that is recording, sending, counting down or holding a
    /// draft to review. Its page stays as it was; nothing else is activated.
    @MainActor private func returnAsideHome() {
        guard homeSteppedAside else { return }
        guard let center = activityCenter, let home = center.window else { clearHomeAside(); return }
        if home.isVisible || home.isMiniaturized { clearHomeAside(); return }
        let agentHolds = agentController.map { $0.isBusy || !$0.canAcceptHomeDraft } ?? false
        guard Self.shouldReturnAsideHome(
            steppedAside: homeSteppedAside,
            liveAvailable: LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
            regular: NSApp.activationPolicy() == .regular, active: NSApp.isActive, hidden: NSApp.isHidden,
            handoffInFlight: liveHandoffTask != nil, homeVisible: home.isVisible,
            homeMiniaturized: home.isMiniaturized, modal: NSApp.modalWindow != nil,
            settingUpPermissions: watch != nil || center.isShowingPermissions,
            panelsBusy: liveController?.isBusy == true || agentHolds) else { return }
        clearHomeAside()
        home.makeKeyAndOrderFront(nil)
    }

    /// Whether the home is (still) stepped aside after a deactivation: only a
    /// home that is neither visible nor minimised, and only if it was already
    /// marked or a hand-off is waiting right now (the hand-off ordered it out).
    nonisolated static func homeAsideAfterResign(wasAside: Bool, handoffInFlight: Bool,
                                                 homeVisible: Bool, homeMiniaturized: Bool) -> Bool {
        guard !homeVisible, !homeMiniaturized else { return false }
        return wasAside || handoffInFlight
    }

    /// The one rule for bringing a stepped-aside home back on reactivation.
    nonisolated static func shouldReturnAsideHome(steppedAside: Bool, liveAvailable: Bool, regular: Bool,
                                                  active: Bool, hidden: Bool, handoffInFlight: Bool,
                                                  homeVisible: Bool, homeMiniaturized: Bool, modal: Bool,
                                                  settingUpPermissions: Bool, panelsBusy: Bool) -> Bool {
        steppedAside && liveAvailable && regular && active && !hidden && !handoffInFlight
            && !homeVisible && !homeMiniaturized && !modal && !settingUpPermissions && !panelsBusy
    }

    // MARK: Live home (the workspace window's Live page)

    /// The home page's hooks, held weakly. Each runs only on the person's own
    /// click or Return there; visiting the page reads the summary and nothing else.
    func wireLiveHome(_ center: ActivityCenter) {
        center.onStartLive = { [weak self] in self?.startLiveFromHome() }
        center.onOpenAgent = { [weak self] in self?.showAgent() }
        center.onRequestAgentDraft = { [weak self] text in self?.requestHomeDraft(text) ?? false }
        center.liveSummary = { [weak self] in
            self?.liveHomeSummary() ?? (available: false, pinned: false, questions: false, save: false, tasks: false)
        }
    }

    /// The installed app shows Live as its home; any other build keeps the
    /// previous page (history at launch, the last page on reopen).
    func presentHome(current: Bool) {
        workspaceWillShow()
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else {
            if current { workspace().presentCurrent() } else { workspace().present() }
            return
        }
        workspace().presentLive()
    }

    /// Window menu: back to the Live home.
    @objc func showLiveHome() {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }
        workspaceWillShow()
        workspace().presentLive()
    }

    /// Back from the Dock after a minimise: the Live home, unless permission
    /// setup is under way there (its watch and page stay as they are).
    func homeAfterMinimize() {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
              watch == nil, let center = activityCenter, !center.isShowingPermissions,
              !center.showingLivePage else { return }
        center.selectLivePage()
    }

    /// An explicit foreground open of the workspace window. In the installed
    /// app it is a regular Mac app while that window is up (Dock, Cmd-Tab, menu
    /// bar); background launches never come here and stay an accessory. Any
    /// hand-off still waiting ends: the person chose something else.
    func workspaceWillShow() {
        cancelLiveHandoff()
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
              NSApp.activationPolicy() != .regular else { return }
        NSApp.setActivationPolicy(.regular)
    }

    /// The workspace window closed: back to a menu-bar utility once it is
    /// really gone, never while an approval card is up.
    func workspaceClosed() {
        cancelLiveHandoff()
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
              NSApp.activationPolicy() == .regular else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self, NSApp.modalWindow == nil, self.activityCenter?.window?.isVisible != true,
                  self.activityCenter?.window?.isMiniaturized != true else { return }
            NSApp.setActivationPolicy(.accessory)
        }
    }

    /// What the home page shows: availability and the person's own Live agent
    /// settings, read only. Makes no panel and changes no setting.
    @MainActor func liveHomeSummary() -> (available: Bool, pinned: Bool, questions: Bool, save: Bool, tasks: Bool) {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else {
            return (available: false, pinned: false, questions: false, save: false, tasks: false)
        }
        let settings = agentController?.preferences ?? LiveAgentDefaults()
        return (available: true, pinned: settings.hasPin, questions: settings.quickQuestions,
                save: settings.quickSave, tasks: settings.quickTasks)
    }

    /// A request typed on the home page goes to the agent panel as an editable
    /// draft through the one manual entry, openAgent(draft:); nothing is sent.
    /// False (and nothing changes) when the text is blank or too long, Haejo
    /// is not the active app, Live is unavailable or busy, or the agent panel
    /// or local Live holds words or a result the draft would replace.
    @MainActor func requestHomeDraft(_ text: String) -> Bool {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
              DesktopSession.current() == .available, NSApp.isActive, NSApp.modalWindow == nil,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              text.unicodeScalars.count <= LiveAgentText.limit else { return false }
        if let live = liveController {
            // A visible Live panel's words, composition, held final or result
            // would be cleared by the switch; a hidden, closed one never blocks.
            guard !live.isBusy, !live.holdsForAgentSwitch(replacing: true) else { return false }
        }
        if let agent = agentController {
            guard !agent.isBusy, agent.canAcceptHomeDraft else { return false }
        }
        openAgent(draft: text)
        return agentController != nil
    }

    /// Bumped by every hand-off and by anything that ends one.
    private var liveHandoffEpoch: UInt64 = 0
    private var liveHandoffTask: Task<Void, Never>?

    enum LiveHandoffStep: Equatable { case waiting, confirmed, abandoned }

    /// ‘라이브 시작’ on the home page. Haejo itself is frontmost there, so Live
    /// cannot pin it: when exactly one regular app's window is the visible one
    /// right behind Haejo's, Haejo's workspace window steps aside, activation is
    /// handed to that app, and Live pins only that exact window once confirmed
    /// in front. Anything else (a different window of the same app, a timeout,
    /// a quit app) opens Live unpinned with its "choose a window" prompt; the
    /// person switching elsewhere gets nothing. Nothing is activated again.
    @MainActor func startLiveFromHome() {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }
        // Busy panels only come forward, exactly as from the menu.
        if liveController?.isBusy == true || agentController?.isBusy == true { showLive(); return }
        // An idle agent panel holding a draft, answer or countdown stays and
        // says why, before the home steps aside or anything is activated; a
        // hand-off's own finish meets the same check again in showLive.
        if agentController?.keepForLiveSwitch() == true { return }
        guard liveHandoffTask == nil else { return }
        guard NSApp.isActive, NSApp.modalWindow == nil, let home = activityCenter?.window,
              home.isVisible, !home.isMiniaturized else { showLive(); return }
        let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]] ?? []
        guard case .success(let expected) = Self.liveHandoffTarget(ownPID: getpid(), windows: rows,
                                                                   app: Self.runningApp),
              let app = NSRunningApplication(processIdentifier: expected.pid), !app.isTerminated,
              app.bundleIdentifier == expected.bundle else {
            // No single window to hand to: Live opens over the home with its
            // own "choose a window, then pin" prompt; Haejo stays as it is.
            showLive(); return
        }
        liveHandoffEpoch &+= 1
        let epoch = liveHandoffEpoch
        home.orderOut(nil)                     // not closed: Dock or the menu bring it back
        NSApp.yieldActivation(to: app)
        app.activate(from: NSRunningApplication.current, options: [])
        liveHandoffTask = Task { @MainActor [weak self] in
            for _ in 0..<12 {                  // about 0.6 s, then give up
                try? await Task.sleep(for: .milliseconds(50))
                guard let self, !Task.isCancelled, self.liveHandoffEpoch == epoch else { return }
                let front = NSWorkspace.shared.frontmostApplication?.processIdentifier
                let current = LiveController.currentTarget()
                switch Self.liveHandoffStep(expected: expected, frontPID: front, ownPID: getpid(), current: current) {
                case .waiting: continue
                case .abandoned, .confirmed:
                    // Confirmed pins only that exact window; another app in front
                    // ends with nothing, or with Live's unpinned prompt if the
                    // expected app quit.
                    self.finishLiveHandoff(Self.liveHandoffFinish(expected: expected, frontPID: front, ownPID: getpid(),
                                                                  current: current,
                                                                  running: Self.handoffAppRunning(expected)),
                                           expected: expected)
                    return
                }
            }
            guard let self, !Task.isCancelled, self.liveHandoffEpoch == epoch else { return }
            // Timed out: one last exact check. A different window of the same
            // app, Haejo still in front, nothing in front or a quit app gets
            // Live's unpinned "choose a window, then pin" prompt; another app
            // the person chose gets nothing.
            let front = NSWorkspace.shared.frontmostApplication?.processIdentifier
            self.finishLiveHandoff(Self.liveHandoffFinish(expected: expected, frontPID: front, ownPID: getpid(),
                                                          current: LiveController.currentTarget(),
                                                          running: Self.handoffAppRunning(expected)),
                                   expected: expected)
        }
    }

    enum LiveHandoffFinish: Equatable { case pin, prompt(LiveTargetIssue, restoreHome: Bool), none }

    /// How a hand-off ends. `.pin` only for the exact expected window of the
    /// still-running expected app in front; Live pins nothing else. Never
    /// activates, yields or unhides anything: the home only comes back
    /// (orderFront, no activation) while Haejo itself is still the active app.
    @MainActor private func finishLiveHandoff(_ finish: LiveHandoffFinish, expected: LiveTarget) {
        liveHandoffTask = nil
        switch finish {
        case .none:
            return
        case .pin:
            LiveController.pinning(.exact(expected)) { showLive() }
        case .prompt(let issue, let restoreHome):
            if restoreHome, NSApp.isActive { activityCenter?.window?.orderFront(nil) }
            LiveController.pinning(.prompt(issue)) { showLive() }
        }
    }

    /// The end of a hand-off from one look at the front app and its window.
    /// Not running (quit, or the pid now belongs to another bundle): prompt.
    /// Haejo in front: its home returns under the prompt. Nothing in front:
    /// prompt. Another app in front: nothing (the person moved on). The
    /// expected app in front: pin only its exact window (same bundle, pid and
    /// window id), any other window of it gets the prompt, never a pin.
    nonisolated static func liveHandoffFinish(expected: LiveTarget, frontPID: pid_t?, ownPID: pid_t,
                                              current: Result<LiveTarget, LiveTargetIssue>,
                                              running: Bool) -> LiveHandoffFinish {
        guard running else { return .prompt(.gone, restoreHome: frontPID == ownPID) }
        if frontPID == ownPID { return .prompt(.noWindow, restoreHome: true) }
        guard let frontPID else { return .prompt(.noWindow, restoreHome: false) }
        guard frontPID == expected.pid else { return .none }
        if case .success(let now) = current, now.sameWindow(as: expected) { return .pin }
        return .prompt(.changed, restoreHome: false)
    }

    /// The hand-off's app is still that live process with the same bundle.
    @MainActor private static func handoffAppRunning(_ expected: LiveTarget) -> Bool {
        guard let app = NSRunningApplication(processIdentifier: expected.pid), !app.isTerminated else { return false }
        return app.bundleIdentifier == expected.bundle
    }

    func cancelLiveHandoff() {
        liveHandoffEpoch &+= 1
        liveHandoffTask?.cancel()
        liveHandoffTask = nil
    }

    /// One poll of a hand-off: confirmed only for the exact expected window of
    /// the expected app in front; another app in front means the person moved
    /// on (nothing more happens); Haejo or the expected app still settling waits.
    nonisolated static func liveHandoffStep(expected: LiveTarget, frontPID: pid_t?, ownPID: pid_t,
                                            current: Result<LiveTarget, LiveTargetIssue>) -> LiveHandoffStep {
        guard let frontPID, frontPID != ownPID else { return .waiting }
        guard frontPID == expected.pid else { return .abandoned }
        if case .success(let now) = current, now.sameWindow(as: expected) { return .confirmed }
        return .waiting
    }

    /// The window right behind Haejo's own: the first visible normal-layer
    /// window of another process, front to back, read from owner pid, layer,
    /// alpha, on-screen flag and bounds only (no titles, no pixels). Its owner
    /// must be a regular app, and LiveTargetPicker must accept that window as
    /// if the app were in front; any other owner fails closed, never skipped.
    nonisolated static func liveHandoffTarget(ownPID: pid_t, windows: [[String: Any]],
                                              app: (pid_t) -> LiveFrontApp?) -> Result<LiveTarget, LiveTargetIssue> {
        for row in windows {
            guard let pid = (row[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value,
                  let layer = (row[kCGWindowLayer as String] as? NSNumber)?.intValue else { continue }
            if pid == ownPID || layer != 0 { continue }
            if let alpha = (row[kCGWindowAlpha as String] as? NSNumber)?.doubleValue, alpha < 0.01 { continue }
            if let onscreen = row[kCGWindowIsOnscreen as String] as? Bool, !onscreen { continue }
            guard let bounds = (row[kCGWindowBounds as String] as? NSDictionary)
                    .flatMap({ CGRect(dictionaryRepresentation: $0 as CFDictionary) }),
                  bounds.width >= 2, bounds.height >= 2 else { continue }
            guard pid > 0, let front = app(pid) else { return .failure(.noFrontApp) }
            return LiveTargetPicker.pick(front: front, ownPID: ownPID, windows: windows)
        }
        return .failure(.noWindow)
    }

    /// A live process's activation facts; the name is display only.
    nonisolated static func runningApp(_ pid: pid_t) -> LiveFrontApp? {
        guard let app = NSRunningApplication(processIdentifier: pid), !app.isTerminated, !app.isHidden else { return nil }
        return LiveFrontApp(pid: pid, bundle: app.bundleIdentifier, name: app.localizedName,
                            regular: app.activationPolicy == .regular)
    }
#else
    // Without Live the workspace keeps its previous pages and behaviour.
    func wireLiveHome(_ center: ActivityCenter) {}
    func presentHome(current: Bool) {
        if current { workspace().presentCurrent() } else { workspace().present() }
    }
    func homeAfterMinimize() {}
    func workspaceWillShow() {}
    func workspaceClosed() {}
#endif
    func workspace() -> ActivityCenter {
        if let activityCenter { return activityCenter }
        let runner = FlowLibraryPage.launcherRunner(root?.appendingPathComponent("launcher/haejo"))
        let center = ActivityCenter(flowPage: FlowLibraryPage(runner:runner), memoryPage:MemoryPage(runner:runner))
        center.onPermissionsSelected = { [weak self] in self?.refreshAll() }
        center.onUninstall = { [weak self] removeData in
            guard let launcher = self?.root?.appendingPathComponent("launcher/haejo") else { return }
            DispatchQueue.global().async {
                let process = Process(); process.executableURL = launcher
                process.arguments = ["uninstall", "--yes"] + (removeData ? ["--remove-data"] : [])
                process.standardOutput = FileHandle.nullDevice; process.standardError = FileHandle.nullDevice
                try? process.run(); process.waitUntilExit()
                DispatchQueue.main.async { self?.quit() }
            }
        }
        center.onClose = { [weak self] in self?.closePermissionGuide(); self?.workspaceClosed() }
        wireLiveHome(center)
        center.installPermissionsView(scrollView, width: contentWidth + scrollerWidth)
        center.updateStatus(badge.stringValue)
        window = center.window
        activityCenter = center
        return center
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        reopen(); return true
    }
    // Sent only when the person starts dragging a window, not for setFrameOrigin.
    func windowWillMove(_ notification: Notification) {
        if (notification.object as? NSWindow) === panel { guideMovedByPerson = true }
    }

    func windowWillClose(_ notification: Notification) {
        guard let closing = notification.object as? NSWindow,
              closing === window || closing === panel else { return }
        closePermissionGuide()
    }

    private func closePermissionGuide() {
        dismissPermissionGuide()
        resume.disarm(pid: getpid())
        render()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationWillTerminate(_ notification: Notification) {
#if HAEJO_LIVE
        liveController?.close()
        agentController?.close()
        endTabMonitor()
#endif
        if let directory = reportDirectory { try? FileManager.default.removeItem(at: directory) }
    }

    // MARK: offscreen snapshots (design review; launches nothing, shows nothing)

    func snapshotRequest() -> (URL, SetupState, Permission?)? {
        let args = CommandLine.arguments
        guard let i = args.firstIndex(of: "--snapshot"), i + 1 < args.count else { return nil }
        var state = SetupState()
        let grants = args.firstIndex(of: "--granted").map { $0 + 1 < args.count ? args[$0 + 1] : "" } ?? ""
        state.accessibility = grants.contains("control"); state.screen = grants.contains("screen")
        let waiting = args.firstIndex(of: "--waiting").flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil }
        return (URL(fileURLWithPath: args[i + 1]), state, waiting == "screen" ? .screen : waiting == "control" ? .control : nil)
    }

    func renderSnapshot(_ request: (URL, SetupState, Permission?)) {
        let (directory, snapshotState, waiting) = request
        do { try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true) }
        catch {
            FileHandle.standardError.write(Data("Snapshot directory unavailable: \(error)\n".utf8))
            exit(1)
        }
        helper = URL(fileURLWithPath: "/Applications/Haejo Helper.app")   // offscreen fixture only
        if let i = CommandLine.arguments.firstIndex(of: "--helper-fixture"), i + 1 < CommandLine.arguments.count {
            helper = URL(fileURLWithPath: CommandLine.arguments[i + 1])
        }
        bundledRuntime = CommandLine.arguments.contains("--standalone")
        setupApp = URL(fileURLWithPath: "/Applications/Haejo.app")
        if let i = CommandLine.arguments.firstIndex(of: "--setup-app-fixture"), i + 1 < CommandLine.arguments.count {
            setupApp = URL(fileURLWithPath: CommandLine.arguments[i + 1])
        }
        root = URL(fileURLWithPath: "/nonexistent")
        resume = SetupResume(marker: directory.appendingPathComponent("resume-setup"))
        if let i = CommandLine.arguments.firstIndex(of: "--brand-assets"), i + 1 < CommandLine.arguments.count {
            snapshotAssets = URL(fileURLWithPath: CommandLine.arguments[i + 1])
        }
        if CommandLine.arguments.contains("--connected") { connection = .current }
        if CommandLine.arguments.contains("--other-install") { connection = .other }
        if CommandLine.arguments.contains("--dark") { NSApp.appearance = NSAppearance(named: .darkAqua) }
        readDesktopSession = { CommandLine.arguments.contains("--screen-locked") ? .locked : .available }
        build(standalonePreview: true)
        state = snapshotState; known = true
        permissionDetails = CommandLine.arguments.contains("--permission-details")
        let permission = waiting ?? state.nextNeeded ?? .control
        if let i = CommandLine.arguments.firstIndex(of: "--control-pane"), i + 1 < CommandLine.arguments.count {
            perAppControl = CommandLine.arguments[i + 1] == "per-app"
        }
        panel.show(for: permission, app: appFor(permission), perApp: perAppControl)
        if let waiting { watch = PermissionWatch(permission: waiting, started: Date()) }
        if CommandLine.arguments.contains("--show-help") { panel.toggleHelp() }
        if CommandLine.arguments.contains("--check-failed") {
            known = state.refresh(nil, expected: "open330.haejo.helper")
            notice = "권한 상태를 확인하지 못했어요. ‘상태 새로고침’을 눌러 다시 확인하세요."
        }
        render()
        if CommandLine.arguments.contains("--pressed") { connectButton.isHighlighted = true }
        if CommandLine.arguments.contains("--compact") { window.setContentSize(NSSize(width: mainWidth, height: 520)) }
        if CommandLine.arguments.contains("--verify-first-request") {
            // Exercise the real button and pasteboard, restoring all original
            // pasteboard item types after the check (including non-text data).
            let board = NSPasteboard.general
            let original = (board.pasteboardItems ?? []).map { item -> NSPasteboardItem in
                let copy = NSPasteboardItem()
                for type in item.types { if let data = item.data(forType: type) { copy.setData(data, forType: type) } }
                return copy
            }
            exampleButton.performClick(nil)
            let copied = board.string(forType: .string) == firstRequest
            board.clearContents(); if !original.isEmpty { board.writeObjects(original) }
            assert(copied, "First request copy failed")
            try? Data("{\"clipboard_exact\":true}\n".utf8).write(to: directory.appendingPathComponent("first-run-check.json"))
        }
        assert(connectButton.isEnabled == (connection != .current))
        assert(!applicationShouldTerminateAfterLastWindowClosed(NSApp))
        assert(panel.icon.helperURL == appFor(permission))
        assert((panel.icon.draggingItem()?.item as? NSURL) == appFor(permission) as NSURL)
        for height: CGFloat in [700, 800, 900] {
            panel.reviewScreen = CGRect(x: 0, y: 0, width: 1280, height: height)
            panel.fitContent()
            assert(panel.reviewScreen!.contains(panel.frame), "Accessory panel outside screen")
        }
        panel.reviewScreen = CommandLine.arguments.contains("--compact")
            ? CGRect(x: 0, y: 0, width: 1280, height: 700) : nil
        panel.fitContent()
        // Check actual AppKit layout, including labels inside nested cards.
        var clipped: [String] = []
        func inspect(_ view: NSView) {
            guard !view.isHidden else { return }
            if let field = view as? NSTextField, !field.stringValue.isEmpty,
               field.frame.height + 1 < field.fittingSize.height {
                clipped.append(field.stringValue)
            }
            for child in view.subviews { inspect(child) }
        }
        contentStack.layoutSubtreeIfNeeded(); panel.contentView?.layoutSubtreeIfNeeded()
        inspect(contentStack); inspect(panel.contentView!)
        assert(clipped.isEmpty, "Clipped labels: \(clipped)")
        if CommandLine.arguments.contains("--compact") {
            if !known || !state.ready || permissionDetails { assert(scrollView.documentView!.frame.height > scrollView.contentSize.height) }
            scrollView.contentView.scroll(to: .zero)
        }
        for scroll in [scrollView!, panel.scroll!] {
            scroll.tile()
            let overflows = scroll.documentView!.frame.height > scroll.contentSize.height + 1
            assert(scroll.verticalScroller!.isHidden != overflows, "Incorrect scrollbar visibility")
            let bounds = scroll.contentView.constrainBoundsRect(scroll.contentView.bounds)
            if scroll.documentView!.frame.width < bounds.width {
                assert(abs(bounds.minX + (bounds.width - scroll.documentView!.frame.width) / 2) < 1,
                       "Unbalanced document margins")
            }
        }
        func save(_ view: NSView, _ name: String) {
            view.layoutSubtreeIfNeeded()
            if !(view is NSScrollView) {
                let size = view.fittingSize
                view.setFrameSize(NSSize(width: max(size.width, view.frame.width), height: max(size.height, 10)))
            }
            view.layoutSubtreeIfNeeded()
            guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
            view.cacheDisplay(in: view.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: directory.appendingPathComponent(name))
        }
        let layout: [String: Any] = ["content_height": window.contentView!.bounds.height,
                                    "document_height": contentStack.frame.height,
                                    "permission_rows_hidden": rows.allSatisfy { $0.isHidden },
                                    "permission_details_expanded": permissionDetails]
        if let data = try? JSONSerialization.data(withJSONObject: layout, options: .sortedKeys) {
            try? data.write(to: directory.appendingPathComponent("layout.json"))
        }
        save(window.contentView!, "setup.png")
        save(panel.contentView!, "panel.png")
        NSApp.terminate(nil)
    }
}

/// Tacto was renamed to Haejo on 2026-11-09. On the first Haejo launch, move the old
/// per-user directories so activity history, preferences, tasks and saved Flows carry
/// over. A directory moves only when the Haejo path is free; nothing is merged or deleted,
/// and symlinks are left alone. Mirrors haejo/legacy_data.py.
func migrateLegacyTactoData() {
    let fm = FileManager.default
    let home = fm.homeDirectoryForCurrentUser
    var dataHome = home.appendingPathComponent(".local/share")
    if let xdg = ProcessInfo.processInfo.environment["XDG_DATA_HOME"], xdg.hasPrefix("/") {
        dataHome = URL(fileURLWithPath: xdg)
    }
    let support = home.appendingPathComponent("Library/Application Support")
    let pairs = [(support.appendingPathComponent("Tacto"), support.appendingPathComponent("Haejo")),
                 (dataHome.appendingPathComponent("tacto"), dataHome.appendingPathComponent("haejo"))]
    for (old, new) in pairs {
        guard let values = try? old.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
              values.isDirectory == true, values.isSymbolicLink != true,
              (try? fm.attributesOfItem(atPath: new.path)) == nil else { continue }
        try? fm.createDirectory(at: new.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? fm.moveItem(at: old, to: new)
    }
}
if !CommandLine.arguments.contains("--snapshot") { migrateLegacyTactoData() }

let app = NSApplication.shared
let delegate = Setup(); app.delegate = delegate
// Menu-bar utility: neither an open settings window nor a background launch
// needs a Dock icon. Explicit reopen still activates the settings window.
app.setActivationPolicy(CommandLine.arguments.contains("--snapshot") ? .prohibited : .accessory)
app.run()
