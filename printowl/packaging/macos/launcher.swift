import AppKit
import WebKit

@main
struct PrintowlLauncher {
    static func main() {
        let application = NSApplication.shared
        let launcher = Launcher()
        application.setActivationPolicy(.regular)
        application.delegate = launcher
        withExtendedLifetime(launcher) {
            application.run()
        }
    }
}

private final class Launcher: NSObject, NSApplicationDelegate, NSMenuItemValidation, WKNavigationDelegate {
    private let status = NSTextField(labelWithString: "로컬 대시보드를 시작하고 있습니다.")
    private let notice = NSTextField(wrappingLabelWithString: "")
    private lazy var noticeBar = NSStackView(views: [notice])
    private lazy var webView: WKWebView = {
        let configuration = WKWebViewConfiguration()
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = self
        view.allowsBackForwardNavigationGestures = true
        return view
    }()
    private var window: NSWindow?
    private var dashboard: URL?
    private var backend: Process?
    private var output: Pipe?
    private var pending = Data()
    private var outputEnded = false
    private var exitCode: Int32?
    private var attachedToExisting = false
    private var launchNotice: String?
    private var launchError: String?

    func applicationDidFinishLaunching(_ notification: Notification) {
        configureMenus()

        let content = makeContentView()
        let displaySize = NSScreen.main?.visibleFrame.size ?? NSSize(width: 1200, height: 850)
        let frame = NSRect(x: 0, y: 0, width: min(1160, displaySize.width - 48), height: min(790, displaySize.height - 48))
        let window = NSWindow(
            contentRect: frame,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "printowl"
        window.contentMinSize = NSSize(width: 370, height: 440)
        window.appearance = NSAppearance(named: .darkAqua)
        window.isReleasedWhenClosed = false
        window.contentView = content
        window.center()
        window.makeKeyAndOrderFront(nil)
        self.window = window
        NSApp.activate(ignoringOtherApps: true)
        startBackend()
    }

    private func configureMenus() {
        let mainMenu = NSMenu()
        let appMenu = NSMenu()
        appMenu.addItem(NSMenuItem(title: "printowl 종료", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        let appItem = NSMenuItem()
        appItem.submenu = appMenu
        mainMenu.addItem(appItem)

        let editMenu = NSMenu(title: "편집")
        editMenu.addItem(withTitle: "잘라내기", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "복사", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "붙여넣기", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "전체 선택", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let editItem = NSMenuItem()
        editItem.submenu = editMenu
        mainMenu.addItem(editItem)

        let viewMenu = NSMenu(title: "보기")
        viewMenu.addItem(withTitle: "새로고침", action: #selector(reloadDashboard), keyEquivalent: "r").target = self
        viewMenu.addItem(withTitle: "뒤로", action: #selector(goBack), keyEquivalent: "[").target = self
        viewMenu.addItem(withTitle: "앞으로", action: #selector(goForward), keyEquivalent: "]").target = self
        let viewItem = NSMenuItem()
        viewItem.submenu = viewMenu
        mainMenu.addItem(viewItem)
        NSApp.mainMenu = mainMenu
    }

    private func makeContentView() -> NSView {
        let dashboardContainer = NSView()
        webView.translatesAutoresizingMaskIntoConstraints = false
        webView.isHidden = true
        dashboardContainer.addSubview(webView)
        status.translatesAutoresizingMaskIntoConstraints = false
        status.lineBreakMode = .byWordWrapping
        status.alignment = .center
        status.maximumNumberOfLines = 3
        status.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        dashboardContainer.addSubview(status)
        NSLayoutConstraint.activate([
            webView.topAnchor.constraint(equalTo: dashboardContainer.topAnchor),
            webView.bottomAnchor.constraint(equalTo: dashboardContainer.bottomAnchor),
            webView.leadingAnchor.constraint(equalTo: dashboardContainer.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: dashboardContainer.trailingAnchor),
            status.centerXAnchor.constraint(equalTo: dashboardContainer.centerXAnchor),
            status.centerYAnchor.constraint(equalTo: dashboardContainer.centerYAnchor),
            status.leadingAnchor.constraint(greaterThanOrEqualTo: dashboardContainer.leadingAnchor, constant: 24),
            status.trailingAnchor.constraint(lessThanOrEqualTo: dashboardContainer.trailingAnchor, constant: -24)
        ])

        notice.font = .systemFont(ofSize: 12)
        notice.textColor = .secondaryLabelColor
        notice.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        noticeBar.orientation = .horizontal
        noticeBar.edgeInsets = NSEdgeInsets(top: 8, left: 16, bottom: 8, right: 16)
        noticeBar.isHidden = true
        let content = NSStackView(views: [noticeBar, dashboardContainer])
        content.orientation = .vertical
        content.alignment = .width
        content.spacing = 0
        content.detachesHiddenViews = true
        return content
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        output?.fileHandleForReading.readabilityHandler = nil
        if !attachedToExisting, let backend = backend, backend.isRunning {
            backend.interrupt()
        }
    }

    private func startBackend() {
        guard let executable = Bundle.main.resourceURL?.appendingPathComponent("backend/printowl"),
              FileManager.default.isExecutableFile(atPath: executable.path) else {
            status.stringValue = "실행 파일을 찾지 못했습니다. 배포 ZIP을 다시 풀어 주세요."
            return
        }
        let process = Process()
        let pipe = Pipe()
        self.output = pipe
        self.backend = process
        process.executableURL = executable
        process.arguments = ["serve", "--port", "0", "--reuse-running"]
        process.standardOutput = pipe
        process.standardError = pipe

        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let chunk = handle.availableData
            if chunk.isEmpty {
                handle.readabilityHandler = nil
            }
            DispatchQueue.main.async {
                if chunk.isEmpty {
                    self?.endOutput()
                } else {
                    self?.receive(chunk)
                }
            }
        }
        process.terminationHandler = { [weak self] finished in
            let exitCode = finished.terminationStatus
            DispatchQueue.main.async {
                self?.exitCode = exitCode
                self?.showTerminationIfReady()
            }
        }
        do {
            try process.run()
        } catch {
            pipe.fileHandleForReading.readabilityHandler = nil
            status.stringValue = "대시보드를 시작할 수 없습니다. 이 앱은 Apple Silicon Mac용입니다."
        }
    }

    private func receive(_ chunk: Data) {
        pending.append(chunk)
        while let newline = pending.firstIndex(of: 10) {
            let line = String(decoding: pending[..<newline], as: UTF8.self)
            pending.removeSubrange(...newline)
            receiveLine(line)
        }
        if pending.count > 8_192 {
            pending.removeAll()
        }
    }

    private func receiveLine(_ line: String) {
        guard let separator = line.firstIndex(of: "=") else { return }
        let value = line[line.index(after: separator)...].trimmingCharacters(in: .newlines)
        guard !value.isEmpty, value.count <= 240 else { return }

        switch line[..<separator] {
        case "PRINTOWL_DASHBOARD", "PRINTOWL_EXISTING":
            guard dashboard == nil,
                  value.range(of: #"^http://127\.0\.0\.1:[0-9]{1,5}/$"#, options: .regularExpression) != nil,
                  let url = URL(string: value), let port = url.port, (1...65_535).contains(port) else { return }
            dashboard = url
            attachedToExisting = line[..<separator] == "PRINTOWL_EXISTING"
            if let launchNotice = launchNotice { showNotice(launchNotice) }
            reloadDashboard()
        case "PRINTOWL_NOTICE":
            launchNotice = value
            if dashboard != nil { showNotice(value) }
        case "PRINTOWL_ERROR":
            launchError = value
        default:
            break
        }
    }

    private func endOutput() {
        if !pending.isEmpty {
            receiveLine(String(decoding: pending, as: UTF8.self))
            pending.removeAll()
        }
        outputEnded = true
        showTerminationIfReady()
    }

    private func showTerminationIfReady() {
        // Process exit and the last pipe read can arrive on the main queue in either order.
        guard outputEnded, let exitCode = exitCode else { return }
        if attachedToExisting && exitCode == 0 { return }
        let message = dashboard == nil ? "대시보드를 시작할 수 없습니다." : "대시보드가 종료되었습니다."
        dashboard = nil
        webView.stopLoading()
        noticeBar.isHidden = true
        showStatus(launchError ?? "\(message) (종료 코드 \(exitCode))")
    }

    private func showNotice(_ message: String) {
        notice.stringValue = message
        noticeBar.isHidden = false
    }

    private func showStatus(_ message: String) {
        webView.isHidden = true
        status.stringValue = message
        status.isHidden = false
    }

    @objc private func reloadDashboard() {
        guard let dashboard = dashboard else { return }
        if webView.isHidden { showStatus("대시보드를 불러오고 있습니다.") }
        if isDashboardURL(webView.url), webView.reload() != nil { return }
        var url = URLComponents(url: dashboard, resolvingAgainstBaseURL: false)
        url?.queryItems = [URLQueryItem(name: "view", value: "print")]
        webView.load(URLRequest(url: url?.url ?? dashboard))
    }

    @objc private func goBack() { webView.goBack() }
    @objc private func goForward() { webView.goForward() }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        switch item.action {
        case #selector(reloadDashboard): return dashboard != nil
        case #selector(goBack): return !webView.isHidden && webView.canGoBack
        case #selector(goForward): return !webView.isHidden && webView.canGoForward
        default: return true
        }
    }

    private func isDashboardURL(_ url: URL?) -> Bool {
        guard let url = url, let dashboard = dashboard else { return false }
        return url.scheme == dashboard.scheme && url.host == dashboard.host && url.port == dashboard.port
            && url.user == nil && url.password == nil
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else {
            decisionHandler(.cancel)
            return
        }
        let userLink = action.navigationType == .linkActivated && action.sourceFrame.isMainFrame
            && isDashboardURL(action.sourceFrame.request.url)
        if isDashboardURL(url) {
            if action.targetFrame?.isMainFrame == true {
                decisionHandler(.allow)
                return
            }
            decisionHandler(.cancel)
            if action.targetFrame == nil && userLink { webView.load(action.request) }
            return
        }
        decisionHandler(.cancel)
        if userLink && url.absoluteString == "https://open-meteo.com/en/docs" {
            NSWorkspace.shared.open(url)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.isForMainFrame && isDashboardURL(response.response.url) ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard isDashboardURL(webView.url) else { return }
        status.isHidden = true
        webView.isHidden = false
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        showLoadFailure(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        showLoadFailure(error)
    }

    private func showLoadFailure(_ error: Error) {
        let failure = error as NSError
        if failure.domain == NSURLErrorDomain && failure.code == NSURLErrorCancelled { return }
        // A denied navigation can report WebKitErrorFrameLoadInterruptedByPolicyChange.
        if failure.domain == "WebKitErrorDomain" && failure.code == 102 && !webView.isHidden { return }
        if dashboard != nil { showStatus("대시보드를 불러올 수 없습니다. ⌘R로 다시 시도해 주세요.") }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if dashboard != nil { showStatus("대시보드 화면이 종료됐습니다. ⌘R로 다시 시도해 주세요.") }
    }
}
