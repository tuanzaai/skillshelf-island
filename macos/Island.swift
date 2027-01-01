import AppKit
import Carbon.HIToolbox
import WebKit

// The only idle hit targets are the two short wings on either side of the camera.
// The wider, keyboard-capable content panel is ordered out when not in use.
struct IslandGeometry {
    let strip: NSRect
    let available: NSRect

    static func camera(on screen: NSScreen) -> IslandGeometry? {
        guard screen.safeAreaInsets.top > 0, let left = screen.auxiliaryTopLeftArea,
              let right = screen.auxiliaryTopRightArea, right.minX > left.maxX else { return nil }
        let wings: CGFloat = 34
        let strip = NSRect(x: left.maxX - wings, y: screen.frame.maxY - screen.safeAreaInsets.top,
                           width: right.minX - left.maxX + 2 * wings, height: screen.safeAreaInsets.top)
        return IslandGeometry(strip: strip, available: screen.visibleFrame)
    }

    var limit: CGFloat { max(165, min(624, strip.minY - available.minY - 12)) }
    func body(height: CGFloat) -> NSRect {
        let width = min(404, available.width - 12)
        let x = max(available.minX + 6, min(strip.midX - width / 2, available.maxX - width - 6))
        let h = min(max(96, ceil(height)), limit)
        return NSRect(x: x.rounded(), y: strip.minY - h, width: width, height: h)
    }
}

private final class ShelfPanel: NSPanel {
    var keyboard = false
    var escape: (() -> Void)?
    var search: (() -> Void)?
    override var canBecomeKey: Bool { keyboard }
    override var canBecomeMain: Bool { false }

    init(keyboard: Bool) {
        super.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                   backing: .buffered, defer: false)
        self.keyboard = keyboard
        isFloatingPanel = true
        isReleasedWhenClosed = false
        isOpaque = false
        backgroundColor = .clear
        hasShadow = keyboard
        isMovable = false
        hidesOnDeactivate = false
        isExcludedFromWindowsMenu = true
        animationBehavior = .none
        level = NSWindow.Level(rawValue: NSWindow.Level.mainMenu.rawValue + 3)
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        appearance = NSAppearance(named: .darkAqua)
    }

    override func sendEvent(_ event: NSEvent) {
        if event.type == .keyDown, event.keyCode == kVK_Escape,
           !((firstResponder as? NSTextInputClient)?.hasMarkedText() ?? false) {
            escape?()
            return
        }
        super.sendEvent(event)
    }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        if event.modifierFlags.intersection(.deviceIndependentFlagsMask) == .command {
            switch event.charactersIgnoringModifiers {
            case "w": escape?(); return true
            case "k": search?(); return true
            default: break
            }
        }
        return super.performKeyEquivalent(with: event)
    }
}

private final class WingButton: NSButton {
    var count = -1
    var flag = "normal"
    var demo = false
    var expanded = false
    var rightClick: (() -> Void)?
    private let mint = NSColor(srgbRed: 0.47, green: 0.92, blue: 0.74, alpha: 1)
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func rightMouseDown(with event: NSEvent) { rightClick?() }
    override func mouseDown(with event: NSEvent) {
        if event.modifierFlags.contains(.control) { rightClick?() }
        else { super.mouseDown(with: event) }
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.black.setFill()
        if expanded {
            bounds.fill()
        } else {
            NSBezierPath(roundedRect: bounds.insetBy(dx: 0, dy: -5).offsetBy(dx: 0, dy: 5),
                         xRadius: 10, yRadius: 10).fill()
        }
        let color: NSColor = demo || flag == "attention" ? .systemOrange :
            flag == "temporary" ? .systemTeal : flag == "evaluating" ? .systemCyan : mint
        let cfg = NSImage.SymbolConfiguration(pointSize: 13, weight: .semibold)
            .applying(.init(paletteColors: [color]))
        if let symbol = NSImage(systemSymbolName: demo || flag == "evaluating" ? "flask.fill" : "square.3.layers.3d",
                                accessibilityDescription: nil)?.withSymbolConfiguration(cfg) {
            let origin = NSPoint(x: 17 - symbol.size.width / 2, y: bounds.midY - symbol.size.height / 2)
            symbol.draw(at: origin, from: .zero, operation: .sourceOver, fraction: isHighlighted ? 0.65 : 1)
        }
        let badge = expanded ? "⌃" : flag == "temporary" ? "◷" : flag == "attention" ? "!" :
            count < 0 ? "··" : count > 99 ? "99+" : String(count)
        let style: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedDigitSystemFont(ofSize: expanded ? 15 : 11.5, weight: .semibold),
            .foregroundColor: color
        ]
        let size = badge.size(withAttributes: style)
        badge.draw(at: NSPoint(x: bounds.maxX - 17 - size.width / 2,
                         y: bounds.midY - size.height / 2 - (expanded ? 3 : 0)), withAttributes: style)
    }
}

final class IslandController: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private let cap = ShelfPanel(keyboard: false)
    private let sheet = ShelfPanel(keyboard: true)
    private let wings = WingButton()
    private let base: URL
    private let demoOnly: Bool
    private var status: NSStatusItem?
    private var preferMenu = false
    private var geometry: IslandGeometry?
    private var contentHeight: CGFloat = 138
    private var monitor: Any?
    private var outside: Any?
    private var hotKey: EventHotKeyRef?
    private var keyHandler: EventHandlerRef?
    private var ready = false
    private var needsSearch = false
    private var lastLimit: CGFloat = 0
    private var runningTest: Bool
    private(set) var web: WKWebView!
    var openLibrary: ((URL) -> Void)?
    var expanded: Bool { sheet.isVisible }
    var hasNotch: Bool { geometry != nil }
    var hasHotKey: Bool { hotKey != nil }

    init(base: URL, demoOnly: Bool, testing: Bool) {
        self.base = base
        self.demoOnly = demoOnly
        self.runningTest = testing
        super.init()
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(self, name: "shelfPanel")
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: 404, height: contentHeight), configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.underPageBackgroundColor = .black
        web.allowsMagnification = false
        web.wantsLayer = true
        web.layer?.cornerRadius = 21
        web.layer?.cornerCurve = .continuous
        web.layer?.masksToBounds = true
        sheet.contentView = web
        sheet.escape = { [weak self] in self?.collapse() }
        sheet.search = { [weak self] in self?.focusSearch() }
        sheet.title = "SkillShelf 快捷面板"
        cap.title = "SkillShelf 刘海"
        wings.title = "SkillShelf"
        wings.isBordered = false
        wings.focusRingType = .none
        wings.target = self
        wings.action = #selector(toggle)
        wings.rightClick = { [weak self] in self?.showMenu() }
        cap.contentView = wings
    }

    func start() {
        if !runningTest { installKey() }
        updateScreen()
        NotificationCenter.default.addObserver(self, selector: #selector(updateScreen),
            name: NSApplication.didChangeScreenParametersNotification, object: nil)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(updateScreen),
            name: NSWorkspace.didWakeNotification, object: nil)
        load(demo: demoOnly)
        expand()
    }

    func stop() {
        collapse()
        cap.orderOut(nil)
        if let status { NSStatusBar.system.removeStatusItem(status) }
        if let hotKey { UnregisterEventHotKey(hotKey) }
        if let keyHandler { RemoveEventHandler(keyHandler) }
        web.configuration.userContentController.removeScriptMessageHandler(forName: "shelfPanel")
        NotificationCenter.default.removeObserver(self)
        NSWorkspace.shared.notificationCenter.removeObserver(self)
    }

    private func load(demo: Bool) {
        ready = false
        wings.demo = demo
        wings.count = -1
        wings.needsDisplay = true
        let route = demo ? "/demo/island" : "/island"
        web.load(URLRequest(url: URL(string: route, relativeTo: base)!.absoluteURL))
    }

    @objc private func updateScreen() {
        geometry = preferMenu ? nil : NSScreen.screens.compactMap { IslandGeometry.camera(on: $0) }.first
        if let geometry {
            if let status { NSStatusBar.system.removeStatusItem(status); self.status = nil }
            cap.setFrame(geometry.strip, display: true)
            cap.orderFrontRegardless()
        } else {
            cap.orderOut(nil)
            if status == nil {
                let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
                item.button?.image = NSImage(systemSymbolName: "square.3.layers.3d", accessibilityDescription: "SkillShelf")
                item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
                item.button?.target = self
                item.button?.action = #selector(statusClicked)
                status = item
            }
        }
        refreshBadge()
        fit()
    }

    private func refreshBadge() {
        let hint = "SkillShelf · " + (wings.demo ? "演示库" : "本机") +
            (wings.count < 0 ? "" : " · 个人启用 \(wings.count) 项") +
            (wings.flag == "evaluating" ? " · Codex 评测中" : "") +
            (hasHotKey ? " · ⌃⌥K" : "") + " · 右键查看菜单"
        wings.setAccessibilityLabel(hint)
        wings.toolTip = hint
        wings.needsDisplay = true
        status?.button?.toolTip = hint
    }

    private func placement() -> IslandGeometry {
        if let geometry { return geometry }
        let window = status?.button?.window
        let screen = window?.screen ?? NSScreen.main ?? NSScreen.screens[0]
        let area = screen.visibleFrame
        let x = window?.frame.midX ?? area.midX
        let top = min(area.maxY, window?.frame.minY ?? area.maxY)
        return IslandGeometry(strip: NSRect(x: x, y: top - 3, width: 0, height: 0), available: area)
    }

    private func fit() {
        guard !NSScreen.screens.isEmpty else { return }
        let geo = placement()
        let goal = geo.body(height: contentHeight)
        if sheet.frame != goal {
            sheet.setFrame(goal, display: true)
            sheet.invalidateShadow()
        }
        if ready && lastLimit != geo.limit {
            lastLimit = geo.limit
            web.evaluateJavaScript("window.skillShelfPanel?.fit(\(Int(geo.limit)))")
        }
    }

    @objc func toggle() {
        if expanded { collapse() }
        else { expand(); sheet.makeKeyAndOrderFront(nil) }
    }

    func expand(search: Bool = false) {
        needsSearch = search
        let wasVisible = expanded
        fit()
        wings.expanded = true
        refreshBadge()
        sheet.alphaValue = 1
        sheet.orderFrontRegardless()
        if !wasVisible {
            listenOutside()
            if !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion && !runningTest {
                let fade = CABasicAnimation(keyPath: "opacity")
                fade.fromValue = 0.35
                fade.toValue = 1.0
                fade.duration = 0.15
                web.layer?.add(fade, forKey: "appear")
            }
        }
        if search { focusSearch() }
        else if ready { web.evaluateJavaScript("window.skillShelfPanel?.open(false)") }
    }

    private func focusSearch() {
        sheet.makeKeyAndOrderFront(nil)
        sheet.makeFirstResponder(web)
        if ready {
            needsSearch = false
            web.evaluateJavaScript("window.skillShelfPanel?.open(true)")
        } else { needsSearch = true }
    }

    func collapse() {
        if let monitor { NSEvent.removeMonitor(monitor); self.monitor = nil }
        if let outside { NSEvent.removeMonitor(outside); self.outside = nil }
        guard expanded else { return }
        sheet.orderOut(nil)
        wings.expanded = false
        refreshBadge()
        needsSearch = false
        if ready { web.evaluateJavaScript("window.skillShelfPanel?.close()") }
    }

    private func listenOutside() {
        let events: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .otherMouseDown]
        // Leave other applications alone during the scripted sample run. A real
        // outside click still cancels a preview in the app and the read-only check.
        if !runningTest {
            outside = NSEvent.addGlobalMonitorForEvents(matching: events) { [weak self] _ in
                self?.collapse()
            }
        }
        monitor = NSEvent.addLocalMonitorForEvents(matching: events) { [weak self] event in
            if let self, event.window !== self.cap, event.window !== self.sheet,
               event.window !== self.status?.button?.window { self.collapse() }
            return event
        }
    }

    @objc private func statusClicked() {
        let event = NSApp.currentEvent
        if event?.type == .rightMouseUp || event?.modifierFlags.contains(.control) == true { showMenu() }
        else { toggle() }
    }
    @objc func changeHost() {
        collapse()
        preferMenu.toggle()
        updateScreen()
    }
    private func showLibrary(_ section: String) {
        let path = (wings.demo || demoOnly ? "/demo" : "/") + section
        if let url = URL(string: path, relativeTo: base)?.absoluteURL { openLibrary?(url) }
    }
    @objc private func library() { showLibrary("") }
    @objc private func usage() { showLibrary("#usage") }
    @objc private func lifecycle() { showLibrary("#lifecycle") }
    @objc private func switchData() { load(demo: !wings.demo); expand() }

    private func showMenu() {
        collapse()
        let menu = NSMenu()
        func item(_ title: String, _ selector: Selector) {
            menu.addItem(withTitle: title, action: selector, keyEquivalent: "").target = self
        }
        item(hasHotKey ? "打开快捷面板    ⌃⌥K" : "打开快捷面板", #selector(toggle))
        item(wings.demo ? "打开完整演示库" : "打开完整技能库", #selector(library))
        item("使用分析", #selector(usage))
        item("维护清单", #selector(lifecycle))
        if !demoOnly { item(wings.demo ? "快捷面板切回本机" : "试用隔离演示库", #selector(switchData)) }
        if NSScreen.screens.contains(where: { IslandGeometry.camera(on: $0) != nil }) {
            item(preferMenu ? "移回屏幕刘海" : "只用菜单栏图标", #selector(changeHost))
        }
        menu.addItem(.separator())
        menu.addItem(withTitle: "退出 SkillShelf", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
    }

    private func installKey() {
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let handler: EventHandlerUPP = { _, _, context in
            guard let context else { return OSStatus(eventNotHandledErr) }
            let owner = Unmanaged<IslandController>.fromOpaque(context).takeUnretainedValue()
            if owner.expanded { owner.collapse() } else { owner.expand(search: true) }
            return noErr
        }
        let context = Unmanaged.passUnretained(self).toOpaque()
        guard InstallEventHandler(GetApplicationEventTarget(), handler, 1, &spec, context, &keyHandler) == noErr else { return }
        let key = EventHotKeyID(signature: 0x53484C46, id: 1)
        RegisterEventHotKey(UInt32(kVK_ANSI_K), UInt32(controlKey | optionKey), key,
                            GetApplicationEventTarget(), 0, &hotKey)
    }

    private func local(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == base.scheme && url.host == base.host && url.port == base.port
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, local(url) else { decisionHandler(.cancel); return }
        if ["/", "/demo"].contains(url.path) {
            decisionHandler(.cancel)
            // Deep links always remain in the data set of the page that issued them.
            let sample = demoOnly || webView.url?.path == "/demo/island"
            if url.path == (sample ? "/demo" : "/") { openLibrary?(url) }
            return
        }
        let allowed = url.path == "/demo/island" || (!demoOnly && url.path == "/island")
        decisionHandler(allowed ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        ready = true
        lastLimit = 0
        fit()
        if expanded && needsSearch { focusSearch() }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        load(demo: wings.demo)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, local(message.frameInfo.request.url),
              let values = message.body as? [String: Any], let h = values["height"] as? NSNumber,
              let count = values["count"] as? Int, let demo = values["demo"] as? Bool,
              h.doubleValue.isFinite, (0...5000).contains(h.intValue) else { return }
        wings.count = count
        wings.flag = values["flag"] as? String ?? "normal"
        wings.demo = demo
        contentHeight = CGFloat(h.doubleValue)
        refreshBadge()
        fit()
    }
}
