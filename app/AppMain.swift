import Cocoa
import WebKit
import Foundation

final class SpeedStatusView: NSView {
    private var upValue = "0.0"
    private var downValue = "0.4"
    private var upUnit = "K/s"
    private var downUnit = "K/s"

    override func hitTest(_ point: NSPoint) -> NSView? {
        nil
    }

    func update(upValue: String, upUnit: String, downValue: String, downUnit: String) {
        self.upValue = upValue
        self.upUnit = upUnit
        self.downValue = downValue
        self.downUnit = downUnit
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        let h = bounds.height
        let color = NSColor.labelColor
        color.setStroke()

        // Small monitor / pulse icon
        let monitor = NSBezierPath(roundedRect: NSRect(x: 4.0, y: (h - 13.0) / 2.0, width: 15.0, height: 12.0), xRadius: 2.0, yRadius: 2.0)
        monitor.lineWidth = 1.15
        monitor.stroke()
        let pulse = NSBezierPath()
        let baseY = h / 2.0
        pulse.move(to: NSPoint(x: 6.0, y: baseY))
        pulse.line(to: NSPoint(x: 8.0, y: baseY))
        pulse.line(to: NSPoint(x: 9.0, y: baseY + 2.8))
        pulse.line(to: NSPoint(x: 10.8, y: baseY - 3.0))
        pulse.line(to: NSPoint(x: 12.2, y: baseY + 0.2))
        pulse.line(to: NSPoint(x: 13.8, y: baseY + 0.2))
        pulse.lineWidth = 1.15
        pulse.lineCapStyle = .round
        pulse.lineJoinStyle = .round
        pulse.stroke()

        // Divider
        NSColor.separatorColor.setStroke()
        let divider = NSBezierPath()
        divider.move(to: NSPoint(x: 24.5, y: 4.0))
        divider.line(to: NSPoint(x: 24.5, y: h - 4.0))
        divider.lineWidth = 1.0
        divider.stroke()

        let font = NSFont.monospacedDigitSystemFont(ofSize: 9, weight: .medium)
        let baseAttrs: [NSAttributedString.Key: Any] = [
            .font: font,
            .foregroundColor: color
        ]
        let valueStyle = NSMutableParagraphStyle()
        valueStyle.alignment = .right
        valueStyle.lineBreakMode = .byClipping
        let valueAttrs: [NSAttributedString.Key: Any] = [
            .font: font,
            .foregroundColor: color,
            .paragraphStyle: valueStyle
        ]
        let unitAttrs: [NSAttributedString.Key: Any] = [
            .font: font,
            .foregroundColor: color
        ]

        func drawLine(arrow: String, value: String, unit: String, y: CGFloat) {
            let lineRect = NSRect(x: 0, y: y, width: bounds.width, height: h / 2.0)
            NSString(string: arrow).draw(at: NSPoint(x: 27.0, y: lineRect.minY + 1.0), withAttributes: baseAttrs)
            NSString(string: value).draw(in: NSRect(x: 36.0, y: y, width: 22.0, height: h / 2.0), withAttributes: valueAttrs)
            NSString(string: unit).draw(at: NSPoint(x: 60.0, y: lineRect.minY + 1.0), withAttributes: unitAttrs)
        }

        drawLine(arrow: "↑", value: upValue, unit: upUnit, y: h / 2.0)
        drawLine(arrow: "↓", value: downValue, unit: downUnit, y: 0.0)
    }
}

private final class WindowDragView: NSView {
    override var mouseDownCanMoveWindow: Bool { true }

    override func mouseDown(with event: NSEvent) {
        if event.clickCount == 2 {
            window?.performZoom(nil)
        } else {
            window?.performDrag(with: event)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var serverProcess: Process?
    private let port = 8787
    private var statusItem: NSStatusItem!
    private var speedTimer: Timer?
    private var isFetchingSpeed = false
    private var statusSummaryItem: NSMenuItem?
    private var speedStatusView: SpeedStatusView?
    private var loginWindow: NSWindow?
    private var loginWebView: WKWebView?
    private var loginRequest: [String: Any]?
    private var loginFinishButton: NSButton?
    private var isFinishingLogin = false

    private var dashboardURL: URL { URL(string: "http://127.0.0.1:\(port)/")! }
    private var healthURL: URL { URL(string: "http://127.0.0.1:\(port)/api/health")! }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMenu()
        setupStatusItem()
        createWindow()
        checkHealth { [weak self] healthy in
            guard let self else { return }
            if healthy {
                self.loadDashboard()
            } else {
                self.startBackend()
                self.waitForBackend(attempt: 0)
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showMainWindow() }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let process = serverProcess, process.isRunning {
            process.terminate()
        }
    }

    private func setupStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: 82)
        if let button = statusItem.button {
            button.title = ""
            button.image = nil
            let view = SpeedStatusView(frame: button.bounds)
            view.autoresizingMask = [.width, .height]
            button.addSubview(view)
            speedStatusView = view
        }

        let menu = NSMenu()
        let summaryItem = NSMenuItem(title: "↑ 0B  ↓ 0B", action: nil, keyEquivalent: "")
        summaryItem.isEnabled = false
        statusSummaryItem = summaryItem
        menu.addItem(summaryItem)
        menu.addItem(NSMenuItem.separator())

        let showItem = NSMenuItem(title: "打开主窗口", action: #selector(showMainWindow), keyEquivalent: "")
        showItem.target = self
        menu.addItem(showItem)

        let reloadItem = NSMenuItem(title: "刷新页面", action: #selector(reloadPage), keyEquivalent: "")
        reloadItem.target = self
        menu.addItem(reloadItem)

        let browserItem = NSMenuItem(title: "在浏览器中打开", action: #selector(openInBrowser), keyEquivalent: "")
        browserItem.target = self
        menu.addItem(browserItem)

        menu.addItem(NSMenuItem.separator())
        let quitItem = NSMenuItem(title: "退出 Clash Verge Monitor", action: #selector(quitApp), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)
        statusItem.menu = menu

        startSpeedUpdates()
    }

    private func startSpeedUpdates() {
        speedTimer?.invalidate()
        let timer = Timer(timeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.fetchSpeed()
        }
        RunLoop.main.add(timer, forMode: .common)
        speedTimer = timer
        fetchSpeed()
    }

    private func fetchSpeed() {
        guard !isFetchingSpeed else { return }
        isFetchingSpeed = true
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/summary")!)
        request.timeoutInterval = 1.0
        request.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: request) { [weak self] data, response, error in
            guard let self else { return }
            defer { DispatchQueue.main.async { self.isFetchingSpeed = false } }
            guard error == nil,
                  (response as? HTTPURLResponse)?.statusCode == 200,
                  let data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async { self.updateSpeedDisplay(up: 0, down: 0, offline: true) }
                return
            }
            let up = obj["rate_up"] as? Double ?? 0
            let down = obj["rate_down"] as? Double ?? 0
            DispatchQueue.main.async { self.updateSpeedDisplay(up: up, down: down, offline: false) }
        }.resume()
    }

    private func updateSpeedDisplay(up: Double, down: Double, offline: Bool) {
        let upParts = offline ? ("--", "K/s") : speedParts(up)
        let downParts = offline ? ("--", "K/s") : speedParts(down)
        speedStatusView?.update(
            upValue: upParts.0, upUnit: upParts.1,
            downValue: downParts.0, downUnit: downParts.1
        )
        statusSummaryItem?.title = "↑ \(offline ? "--" : formattedRate(up))  ↓ \(offline ? "--" : formattedRate(down))"
    }

    private func speedParts(_ bytesPerSecond: Double) -> (String, String) {
        let value = max(0, bytesPerSecond)
        let unit: String
        let scaled: Double
        if value < 1024 * 1024 {
            scaled = value / 1024.0
            unit = "K/s"
        } else if value < 1024 * 1024 * 1024 {
            scaled = value / 1024.0 / 1024.0
            unit = "M/s"
        } else {
            scaled = value / 1024.0 / 1024.0 / 1024.0
            unit = "G/s"
        }
        let number = scaled >= 100 ? String(format: "%.0f", scaled) : String(format: "%.1f", scaled)
        return (number, unit)
    }

    private func formattedRate(_ bytesPerSecond: Double) -> String {
        let value = max(0, bytesPerSecond)
        if value < 1024 * 1024 {
            return String(format: "%.1f KiB/s", value / 1024.0)
        }
        if value < 1024 * 1024 * 1024 {
            return String(format: "%.1f MiB/s", value / 1024.0 / 1024.0)
        }
        return String(format: "%.1f GiB/s", value / 1024.0 / 1024.0 / 1024.0)
    }

    @objc private func showMainWindow() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }

    private func setupMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 Clash Verge Monitor", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "退出", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redoItem = NSMenuItem(title: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(redoItem)
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        let viewMenuItem = NSMenuItem()
        mainMenu.addItem(viewMenuItem)
        let viewMenu = NSMenu(title: "显示")
        let sidebarItem = NSMenuItem(title: "显示/隐藏侧边栏", action: #selector(toggleSidebar), keyEquivalent: "\\")
        sidebarItem.target = self
        viewMenu.addItem(sidebarItem)
        viewMenu.addItem(NSMenuItem.separator())
        let reloadItem = NSMenuItem(title: "刷新页面", action: #selector(reloadPage), keyEquivalent: "r")
        reloadItem.target = self
        viewMenu.addItem(reloadItem)
        let browserItem = NSMenuItem(title: "在浏览器中打开", action: #selector(openInBrowser), keyEquivalent: "o")
        browserItem.target = self
        viewMenu.addItem(browserItem)
        viewMenuItem.submenu = viewMenu
        NSApp.mainMenu = mainMenu
    }

    private func createWindow() {
        let rect = NSRect(x: 0, y: 0, width: 1320, height: 900)
        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "Clash Verge Monitor"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.backgroundColor = NSColor(name: nil) { appearance in
            appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
                ? NSColor(srgbRed: 0.047, green: 0.063, blue: 0.090, alpha: 1.0)
                : NSColor(srgbRed: 0.957, green: 0.965, blue: 0.976, alpha: 1.0)
        }
        window.minSize = NSSize(width: 980, height: 680)
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("ClashVergeTrafficMonitorWindow")

        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        let userContentController = WKUserContentController()
        userContentController.add(self, name: "openLogin")
        userContentController.add(self, name: "windowControl")
        config.userContentController = userContentController

        let container = NSView(frame: rect)
        window.contentView = container

        webView = WKWebView(frame: container.bounds, configuration: config)
        webView.translatesAutoresizingMaskIntoConstraints = false
        webView.navigationDelegate = self
        container.addSubview(webView)

        let dragView = WindowDragView()
        dragView.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(dragView)

        NSLayoutConstraint.activate([
            webView.topAnchor.constraint(equalTo: container.topAnchor),
            webView.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            webView.bottomAnchor.constraint(equalTo: container.bottomAnchor),

            dragView.topAnchor.constraint(equalTo: container.topAnchor),
            dragView.leadingAnchor.constraint(equalTo: container.leadingAnchor, constant: 78),
            dragView.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            dragView.heightAnchor.constraint(equalToConstant: 28),
        ])

        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        webView.loadHTMLString("""
        <html><head><meta charset="utf-8"><style>
        body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#f4f6f9;color:#647084;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
        .box{text-align:center}.spinner{width:24px;height:24px;border:2px solid #e1e4ea;border-top-color:#5550e6;border-radius:50%;margin:0 auto 12px;animation:spin .8s linear infinite}
        @keyframes spin{to{transform:rotate(360deg)}}@media(prefers-color-scheme:dark){body{background:#0c1017;color:#94a3b8}.spinner{border-color:#232a36;border-top-color:#8b7cff}}
        </style></head><body><div class="box"><div class="spinner"></div><div>正在启动流量统计…</div></div></body></html>
        """, baseURL: nil)
    }

    private func checkHealth(completion: @escaping (Bool) -> Void) {
        var request = URLRequest(url: healthURL)
        request.timeoutInterval = 1.0
        request.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: request) { data, response, error in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200 && data != nil
            DispatchQueue.main.async { completion(ok) }
        }.resume()
    }

    private func waitForBackend(attempt: Int) {
        guard attempt < 60 else {
            showError("后台服务启动超时。\n请确认 Clash Verge 正在运行，且 8787 端口没有被占用。")
            return
        }
        checkHealth { [weak self] healthy in
            guard let self else { return }
            if healthy {
                self.loadDashboard()
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                    self.waitForBackend(attempt: attempt + 1)
                }
            }
        }
    }

    private func startBackend() {
        guard let resourceURL = Bundle.main.resourceURL else {
            showError("找不到应用资源目录。")
            return
        }
        let backendDir = resourceURL.appendingPathComponent("backend", isDirectory: true)
        let script = backendDir.appendingPathComponent("monitor.py")
        guard FileManager.default.fileExists(atPath: script.path) else {
            showError("找不到后台脚本：\(script.path)")
            return
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [
            script.path, "--host", "127.0.0.1", "--port", "\(port)", "--no-open",
            "--parent-pid", "\(ProcessInfo.processInfo.processIdentifier)"
        ]
        process.currentDirectoryURL = backendDir
        var env = ProcessInfo.processInfo.environment
        env["CVTM_PORT"] = "\(port)"
        process.environment = env

        let logDir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs", isDirectory: true)
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logURL = logDir.appendingPathComponent("ClashVergeTrafficMonitorApp.log")
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        if let handle = try? FileHandle(forWritingTo: logURL) {
            handle.seekToEndOfFile()
            process.standardOutput = handle
            process.standardError = handle
        }

        do {
            try process.run()
            serverProcess = process
        } catch {
            showError("启动后台服务失败：\(error.localizedDescription)")
        }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "windowControl" {
            guard let payload = message.body as? [String: Any],
                  let action = payload["action"] as? String else {
                return
            }
            if action == "drag" {
                if let event = NSApp.currentEvent, event.type == .leftMouseDown || event.type == .leftMouseDragged {
                    window.performDrag(with: event)
                }
            } else if action == "zoom" {
                window.performZoom(nil)
            }
            return
        }
        guard message.name == "openLogin",
              let payload = message.body as? [String: Any],
              let urlString = payload["url"] as? String,
              !urlString.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return
        }
        openLoginWindow(payload: payload)
    }

    private func openLoginWindow(payload: [String: Any]) {
        if let loginWindow {
            loginWindow.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        guard let raw = payload["url"] as? String else { return }
        let normalized = raw.hasPrefix("http://") || raw.hasPrefix("https://") ? raw : "https://" + raw
        guard let parsed = URL(string: normalized),
              let host = parsed.host else {
            showLoginError("网址格式不正确")
            return
        }
        let loginURL: URL
        if !parsed.path.isEmpty && parsed.path != "/" || parsed.fragment != nil {
            loginURL = parsed
        } else {
            loginURL = URL(string: "\(parsed.scheme ?? "https")://\(host)/") ?? parsed
        }

        let size = NSSize(width: 980, height: 780)
        let loginWindow = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: size.width, height: size.height),
            styleMask: [.titled, .resizable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        loginWindow.title = "登录 - Clash Verge Monitor"
        loginWindow.minSize = NSSize(width: 760, height: 560)
        loginWindow.center()
        loginWindow.isReleasedWhenClosed = false

        let content = NSView(frame: NSRect(x: 0, y: 0, width: size.width, height: size.height))
        let bottomHeight: CGFloat = 52
        let config = WKWebViewConfiguration()
        // Use an isolated ephemeral data store so logging in with a second account
        // on the same website never reuses or invalidates an existing account's session.
        config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: NSRect(x: 0, y: bottomHeight, width: size.width, height: size.height - bottomHeight), configuration: config)
        web.autoresizingMask = [.width, .height]

        let bar = NSView(frame: NSRect(x: 0, y: 0, width: size.width, height: bottomHeight))
        bar.autoresizingMask = [.width, .maxYMargin]
        bar.wantsLayer = true
        bar.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor

        let hint = NSTextField(labelWithString: "完成网页登录后点击「完成登录」")
        hint.textColor = .secondaryLabelColor
        hint.font = NSFont.systemFont(ofSize: 11)
        hint.frame = NSRect(x: 16, y: 18, width: 340, height: 18)
        hint.autoresizingMask = [.maxXMargin]
        bar.addSubview(hint)

        let cancel = NSButton(title: "取消", target: self, action: #selector(cancelBrowserLogin))
        cancel.bezelStyle = .rounded
        cancel.frame = NSRect(x: size.width - 196, y: 10, width: 84, height: 32)
        cancel.autoresizingMask = [.minXMargin, .maxYMargin]
        bar.addSubview(cancel)

        let finish = NSButton(title: "完成登录", target: self, action: #selector(finishBrowserLogin))
        finish.bezelStyle = .rounded
        finish.keyEquivalent = "\r"
        finish.frame = NSRect(x: size.width - 104, y: 10, width: 90, height: 32)
        finish.autoresizingMask = [.minXMargin, .maxYMargin]
        bar.addSubview(finish)
        loginFinishButton = finish
        isFinishingLogin = false

        content.addSubview(web)
        content.addSubview(bar)
        loginWindow.contentView = content

        self.loginRequest = payload
        self.loginWebView = web
        self.loginWindow = loginWindow
        web.load(URLRequest(url: loginURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20))
        loginWindow.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func showLoginError(_ message: String) {
        isFinishingLogin = false
        loginFinishButton?.isEnabled = true
        loginFinishButton?.title = "完成登录"
        let alert = NSAlert()
        alert.messageText = "登录失败"
        alert.informativeText = message
        alert.alertStyle = .warning
        alert.addButton(withTitle: "好")
        alert.runModal()
    }

    @objc private func finishBrowserLogin() {
        guard !isFinishingLogin, let webView = loginWebView, let request = loginRequest else { return }
        isFinishingLogin = true
        loginFinishButton?.isEnabled = false
        loginFinishButton?.title = "保存中…"
        webView.configuration.websiteDataStore.httpCookieStore.getAllCookies { [weak self] cookies in
            guard let self else { return }
            guard let targetURL = request["url"] as? String else { return }
            let targetHost = URL(string: targetURL.hasPrefix("http") ? targetURL : "https://" + targetURL)?.host ?? ""
            let filtered = cookies.filter { cookie in
                let domain = cookie.domain.trimmingCharacters(in: CharacterSet(charactersIn: "."))
                return targetHost == domain || targetHost.hasSuffix("." + domain) || domain.hasSuffix("." + targetHost)
            }
            guard !filtered.isEmpty else {
                DispatchQueue.main.async { self.showLoginError("没有捕获到登录 Cookie，请确认已经登录成功") }
                return
            }
            let cookieItems: [[String: Any]] = filtered.map { cookie in
                var item: [String: Any] = [
                    "name": cookie.name,
                    "value": cookie.value,
                    "domain": cookie.domain,
                    "path": cookie.path,
                    "secure": cookie.isSecure,
                    "http_only": cookie.isHTTPOnly
                ]
                if let expires = cookie.expiresDate {
                    item["expires"] = Int(expires.timeIntervalSince1970)
                }
                return item
            }
            var payload: [String: Any] = ["url": targetURL, "cookies": cookieItems]
            if let name = request["name"] as? String, !name.isEmpty { payload["name"] = name }
            if let username = request["username"] as? String, !username.isEmpty { payload["username"] = username }
            if let accountId = request["id"] as? String, !accountId.isEmpty { payload["id"] = accountId }
            if let enabled = request["enabled"] as? Bool { payload["enabled"] = enabled }
            if let checkinURL = request["checkin_url"] as? String, !checkinURL.isEmpty { payload["checkin_url"] = checkinURL }
            self.postLoginCookies(payload: payload)
        }
    }

    private func postLoginCookies(payload: [String: Any]) {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/checkin/session"),
              let data = try? JSONSerialization.data(withJSONObject: payload, options: []) else {
            showLoginError("无法提交登录信息")
            return
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = data
        URLSession.shared.dataTask(with: request) { [weak self] data, response, error in
            guard let self else { return }
            DispatchQueue.main.async {
                if error != nil {
                    self.showLoginError(error?.localizedDescription ?? "提交登录信息失败")
                    return
                }
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                let bodyText = data.flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
                if status == 200, let bodyData = data,
                   let obj = try? JSONSerialization.jsonObject(with: bodyData) as? [String: Any],
                   obj["ok"] as? Bool == true {
                    self.completeBrowserLogin(result: bodyText)
                } else {
                    var message = "登录信息保存失败"
                    if let bodyData = data,
                       let obj = try? JSONSerialization.jsonObject(with: bodyData) as? [String: Any],
                       let error = obj["error"] as? String {
                        message = error
                    }
                    self.showLoginError(message)
                }
            }
        }.resume()
    }

    private func completeBrowserLogin(result: String) {
        let requestId = (loginRequest?["requestId"] as? String) ?? ""
        if !requestId.isEmpty {
            let js = "window.cvtmCheckinLoginResult(\(jsonString(requestId)), \(jsonString(result)));"
            webView?.evaluateJavaScript(js, completionHandler: nil)
        }
        loginWindow?.close()
        loginWindow = nil
        loginWebView = nil
        loginRequest = nil
        loginFinishButton = nil
        isFinishingLogin = false
    }

    private func jsonString(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: value, options: [.fragmentsAllowed]) else {
            return "\"\""
        }
        return String(data: data, encoding: .utf8) ?? "\"\""
    }

    @objc private func cancelBrowserLogin() {
        let requestId = (loginRequest?["requestId"] as? String) ?? ""
        if !requestId.isEmpty, let result = try? JSONSerialization.data(withJSONObject: ["ok": false, "error": "已取消"], options: []), let text = String(data: result, encoding: .utf8) {
            let js = "window.cvtmCheckinLoginResult(\(jsonString(requestId)), \(jsonString(text)));"
            webView?.evaluateJavaScript(js, completionHandler: nil)
        }
        loginWindow?.close()
        loginWindow = nil
        loginWebView = nil
        loginRequest = nil
        loginFinishButton = nil
        isFinishingLogin = false
    }

    private func loadDashboard() {
        webView.load(URLRequest(url: dashboardURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10))
        window.makeKeyAndOrderFront(nil)
    }

    private func showError(_ message: String) {
        let escaped = message
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
            .replacingOccurrences(of: "\n", with: "<br>")
        webView.loadHTMLString("""
        <html><head><meta charset="utf-8"><style>
        body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#f5f6f8;color:#1f2633;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
        .box{max-width:520px;line-height:1.7;padding:28px;border:1px solid #e7e9ee;border-radius:12px;background:#fff}
        h2{margin:0 0 10px;font-size:16px}@media(prefers-color-scheme:dark){body{background:#0d1017;color:#e5e9f0}.box{background:#151a23;border-color:#252b37}}
        </style></head><body><div class="box"><h2>无法打开流量统计</h2>\(escaped)</div></body></html>
        """, baseURL: nil)
    }

    @objc private func toggleSidebar() {
        webView?.evaluateJavaScript("window.cvtmToggleSidebar && window.cvtmToggleSidebar();", completionHandler: nil)
    }

    @objc private func reloadPage() {
        webView.reload()
    }

    @objc private func openInBrowser() {
        NSWorkspace.shared.open(dashboardURL)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
