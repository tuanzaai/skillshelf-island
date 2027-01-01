import AppKit
import WebKit

// One local service for the native island, the full library and the isolated trial.
final class SkillShelf: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate {
    private let process = Process()
    private var windows = [NSWindow]()
    private var base: URL?
    private var island: IslandController?
    private var stopping = false
    private var smoke = CommandLine.arguments.contains("--smoke-demo")
    private var demoOnly: Bool { smoke || CommandLine.arguments.contains("--demo") }
    private var active: WKWebView? { NSApp.keyWindow?.contentView as? WKWebView }

    func applicationDidFinishLaunching(_ note: Notification) {
        installMenus()
        guard let resources = Bundle.main.resourceURL else {
            return error("找不到应用资源，请重新构建 SkillShelf。")
        }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let candidates = ["/usr/bin/python3", "/opt/homebrew/bin/python3",
                          home + "/.local/bin/python3.12", "/usr/local/bin/python3"]
        guard let python = candidates.first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else {
            return error("未找到 Python 3。请安装 Python 3.11 或更高版本后重试。")
        }
        process.executableURL = URL(fileURLWithPath: python)
        process.currentDirectoryURL = resources
        process.arguments = ["-B", "server.py", "--desktop", "--port", "0"] + (demoOnly ? ["--demo"] : [])
        var env = ProcessInfo.processInfo.environment
        env["PYTHONIOENCODING"] = "utf-8"
        for key in ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"] { env.removeValue(forKey: key) }
        process.environment = env
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardInput = FileHandle.nullDevice
        process.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                if let self = self, !self.stopping {
                    self.error("本地服务已停止。请检查 Python 版本和应用资源，然后重新打开。")
                }
            }
        }
        do { try process.run() } catch {
            return self.error("无法启动本地服务。请检查 Python 版本和应用权限。")
        }
        DispatchQueue.global(qos: .userInitiated).async {
            let data = pipe.fileHandleForReading.availableData
            let line = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                guard let url = URL(string: line), url.host == "127.0.0.1",
                      url.scheme == "http", url.port != nil else {
                    return self.error("本地地址不可用。请检查应用是否完整。")
                }
                self.base = url
                if self.smoke {
                    self.makeWindow(url)
                } else {
                    let island = IslandController(base: url, demoOnly: self.demoOnly, testing: false)
                    self.island = island
                    island.openLibrary = { [weak self] url in
                        self?.makeWindow(url)
                    }
                    island.start()
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 25) {
            if self.base == nil || self.smoke { self.error("应用启动超时。") }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if windows.isEmpty { island?.expand(); return false }
        return true
    }
    func applicationWillTerminate(_ notification: Notification) {
        stopping = true
        island?.stop()
        if process.isRunning { process.terminate() }
    }
    func windowWillClose(_ notification: Notification) {
        windows.removeAll { $0 === notification.object as? NSWindow }
        if windows.isEmpty && !stopping && !smoke {
            NSApp.setActivationPolicy(.accessory)
        }
    }
    private func error(_ message: String) {
        guard !stopping else { return }
        stopping = true
        if smoke {
            if process.isRunning { process.terminate() }
            fputs(message + "\n", stderr)
            exit(1)
        }
        let alert = NSAlert()
        alert.messageText = "SkillShelf"
        alert.informativeText = message
        alert.addButton(withTitle: "退出")
        alert.runModal()
        NSApp.terminate(nil)
    }

    @discardableResult private func makeWindow(_ url: URL) -> WKWebView {
        island?.collapse()
        if !smoke {
            NSApp.setActivationPolicy(.regular)
            if let window = windows.first(where: {
                ($0.contentView as? WKWebView)?.url?.absoluteString == url.absoluteString
            }), let view = window.contentView as? WKWebView {
                window.deminiaturize(nil)
                window.makeKeyAndOrderFront(nil)
                NSApp.activate(ignoringOtherApps: true)
                return view
            }
        }
        let frame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1350, height: 920)
        let area = NSRect(x: 0, y: 0, width: min(1380, frame.width - 40), height: min(915, frame.height - 64))
        let window = NSWindow(contentRect: area, styleMask: [.titled, .closable, .resizable, .miniaturizable],
                              backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.title = url.path == "/demo" ? "SkillShelf  ·  演示库" : "SkillShelf"
        window.minSize = NSSize(width: 410, height: 510)
        window.delegate = self
        let config = WKWebViewConfiguration()
        if let island { config.websiteDataStore = island.web.configuration.websiteDataStore }
        else if smoke { config.websiteDataStore = .nonPersistent() }
        let view = WKWebView(frame: area, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsBackForwardNavigationGestures = true
        window.contentView = view
        windows.append(window)
        window.center()
        if windows.count > 1 { window.setFrameOrigin(NSPoint(x: window.frame.minX + 16, y: window.frame.minY - 18)) }
        if !smoke {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        view.load(URLRequest(url: url))
        return view
    }

    private func permitted(_ url: URL?) -> Bool {
        guard let base, let url else { return false }
        return url.scheme == base.scheme && url.host == base.host && url.port == base.port
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(permitted(action.request.url) ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, permitted(url) { makeWindow(url) }
        return nil
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { self.error("无法连接本机服务，请重新打开应用。") }
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if smoke { checkDemo(webView) }
    }
    private func checkDemo(_ view: WKWebView) {
        let expression = """
        document.documentElement.dataset.scope === 'sample' &&
        !document.querySelector('.layout').hidden &&
        document.querySelectorAll('.agent-card').length === 3 &&
        document.querySelectorAll('button[role=switch]').length > 0
        """
        view.evaluateJavaScript(expression) { result, err in
            if (result as? Bool) == true {
                print("WKWebView demo library ready")
                self.smoke = false
                NSApp.terminate(nil)
            } else if err != nil {
                self.error("原生窗口检查失败。")
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.checkDemo(view) }
            }
        }
    }

    @objc private func demo() {
        if let base, let url = URL(string: "/demo", relativeTo: base)?.absoluteURL { makeWindow(url) }
    }
    @objc private func newMain() { if let url = base { makeWindow(url) } }
    @objc private func quick() { island?.toggle() }
    @objc private func refresh() { active?.reloadFromOrigin() }
    @objc private func zoomIn() { if let view = active { view.pageZoom = min(2, view.pageZoom + 0.1) } }
    @objc private func zoomOut() { if let view = active { view.pageZoom = max(0.7, view.pageZoom - 0.1) } }
    @objc private func resetZoom() { active?.pageZoom = 1 }
    @objc private func openBrowser() {
        guard let target = active?.url ?? base, permitted(target) else { return }
        for name in ["Aside", "Safari"] {
            let app = URL(fileURLWithPath: "/Applications/\(name).app")
            if FileManager.default.fileExists(atPath: app.path) {
                NSWorkspace.shared.open([target], withApplicationAt: app, configuration: NSWorkspace.OpenConfiguration())
                return
            }
        }
    }
    private func installMenus() {
        let bar = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            item.submenu = NSMenu(title: title)
            bar.addItem(item)
            return item.submenu!
        }
        let app = menu("SkillShelf")
        app.addItem(withTitle: "关于 SkillShelf", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "隐藏 SkillShelf", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "退出 SkillShelf", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let file = menu("窗口")
        file.addItem(withTitle: "显示或收起快捷面板", action: #selector(quick), keyEquivalent: "").target = self
        file.addItem(withTitle: "打开技能库", action: #selector(newMain), keyEquivalent: "n").target = self
        file.addItem(withTitle: "打开隔离演示库", action: #selector(demo), keyEquivalent: "d").target = self
        file.addItem(withTitle: "在浏览器打开", action: #selector(openBrowser), keyEquivalent: "").target = self
        file.addItem(.separator())
        file.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        file.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let edit = menu("编辑")
        for (title, selector, key) in [("撤销编辑","undo:","z"), ("重做","redo:","Z"),
                                       ("剪切","cut:","x"), ("拷贝","copy:","c"),
                                       ("粘贴","paste:","v"), ("全选","selectAll:","a")] {
            edit.addItem(withTitle: title, action: Selector(selector), keyEquivalent: key)
        }
        let view = menu("显示")
        view.addItem(withTitle: "重新载入", action: #selector(refresh), keyEquivalent: "r").target = self
        view.addItem(withTitle: "放大", action: #selector(zoomIn), keyEquivalent: "=").target = self
        view.addItem(withTitle: "缩小", action: #selector(zoomOut), keyEquivalent: "-").target = self
        view.addItem(withTitle: "实际大小", action: #selector(resetZoom), keyEquivalent: "0").target = self
        NSApp.mainMenu = bar
    }
}

@main
struct SkillShelfMain {
    static func main() {
        let application = NSApplication.shared
        let delegate = SkillShelf()
        application.setActivationPolicy(.accessory)
        application.delegate = delegate
        withExtendedLifetime(delegate) { application.run() }
    }
}
