import AppKit
import WebKit

private enum RemoteDashboard {
    static let preferenceKey = "PrintowlRemoteDashboardURL"

    static func address(_ value: String) -> URL? {
        let input = value.trimmingCharacters(in: .whitespacesAndNewlines)
        let label = #"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"#
        let pattern = #"^https://\#(label)\.\#(label)\.ts\.net(?::(?:443|8443))?/?\z"#
        guard input.utf8.allSatisfy({ $0 < 128 }),
              input.range(of: pattern, options: [.regularExpression, .caseInsensitive]) != nil,
              var components = URLComponents(string: input.lowercased()) else { return nil }
        if components.port == 443 { components.port = nil }
        components.path = "/"
        return components.url
    }

    static func configure(_ arguments: [String]) -> Bool {
        switch arguments.first {
        case "--set-remote-dashboard":
            guard arguments.count == 2, let url = address(arguments[1]) else {
                let message = "장비와 tailnet 이름이 포함된 .ts.net HTTPS 주소를 입력하세요. 지원 포트는 443과 8443입니다.\n"
                FileHandle.standardError.write(Data(message.utf8))
                exit(EXIT_FAILURE)
            }
            UserDefaults.standard.set(url.absoluteString, forKey: preferenceKey)
        case "--use-local-dashboard":
            guard arguments.count == 1 else { exit(EXIT_FAILURE) }
            UserDefaults.standard.removeObject(forKey: preferenceKey)
        default:
            return false
        }
        return true
    }
}

@main
struct PrintowlLauncher {
    static func main() {
        if RemoteDashboard.configure(Array(CommandLine.arguments.dropFirst())) { return }
        let application = NSApplication.shared
        let launcher = Launcher()
        application.setActivationPolicy(.regular)
        application.delegate = launcher
        withExtendedLifetime(launcher) {
            application.run()
        }
    }
}

private final class Launcher: NSObject, NSApplicationDelegate, NSMenuItemValidation, WKNavigationDelegate, WKUIDelegate {
    private let status = NSTextField(labelWithString: "로컬 대시보드를 시작하고 있습니다.")
    private let notice = NSTextField(wrappingLabelWithString: "")
    private let remoteAddress = UserDefaults.standard.string(forKey: RemoteDashboard.preferenceKey)
    private var isRemote: Bool { remoteAddress != nil }
    private lazy var noticeBar = NSStackView(views: [notice])
    private lazy var webView: WKWebView = {
        let configuration = WKWebViewConfiguration()
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        if isRemote { configuration.websiteDataStore = .nonPersistent() }
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = self
        view.uiDelegate = self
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
        window.title = isRemote ? "printowl · 원격 모니터" : "printowl"
        window.contentMinSize = NSSize(width: 370, height: 440)
        window.appearance = NSAppearance(named: .darkAqua)
        window.isReleasedWhenClosed = false
        window.contentView = content
        window.center()
        window.makeKeyAndOrderFront(nil)
        self.window = window
        NSApp.activate(ignoringOtherApps: true)
        if let remoteAddress = remoteAddress {
            guard let address = RemoteDashboard.address(remoteAddress) else {
                showStatus("원격 주소가 올바르지 않습니다. 연결 메뉴에서 주소를 다시 설정해 주세요.")
                return
            }
            dashboard = address
            reloadDashboard()
        } else {
            startBackend()
        }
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

        let connectionMenu = NSMenu(title: "연결")
        connectionMenu.addItem(withTitle: "원격 모니터 설정…", action: #selector(configureRemoteDashboard), keyEquivalent: "").target = self
        connectionMenu.addItem(withTitle: "로컬 대시보드 사용", action: #selector(useLocalDashboard), keyEquivalent: "").target = self
        let connectionItem = NSMenuItem()
        connectionItem.submenu = connectionMenu
        mainMenu.addItem(connectionItem)

        NSApp.mainMenu = mainMenu
    }

    @objc private func configureRemoteDashboard() {
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 360, height: 24))
        field.stringValue = UserDefaults.standard.string(forKey: RemoteDashboard.preferenceKey) ?? ""
        field.placeholderString = "https://device.tailnet.ts.net:8443"
        let alert = NSAlert()
        alert.messageText = "원격 모니터 주소"
        alert.informativeText = "Tailscale Serve의 전체 HTTPS 주소를 입력하세요."
        alert.accessoryView = field
        alert.addButton(withTitle: "저장")
        alert.addButton(withTitle: "취소")
        alert.window.initialFirstResponder = field
        while alert.runModal() == .alertFirstButtonReturn {
            guard let url = RemoteDashboard.address(field.stringValue) else {
                alert.informativeText = "장비와 tailnet 이름이 포함된 .ts.net HTTPS 주소를 입력하세요. 지원 포트는 443과 8443입니다."
                continue
            }
            UserDefaults.standard.set(url.absoluteString, forKey: RemoteDashboard.preferenceKey)
            showNotice("원격 주소를 저장했습니다. 앱을 다시 열면 원격 모니터가 표시됩니다.")
            return
        }
    }

    @objc private func useLocalDashboard() {
        UserDefaults.standard.removeObject(forKey: RemoteDashboard.preferenceKey)
        showNotice("앱을 다시 열면 로컬 대시보드가 표시됩니다.")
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
        if webView.isHidden {
            showStatus(isRemote ? "원격 모니터에 연결하고 있습니다." : "대시보드를 불러오고 있습니다.")
        }
        if isDashboardURL(webView.url), webView.reload() != nil { return }
        if isRemote {
            webView.load(URLRequest(url: dashboard))
            return
        }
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
        case #selector(useLocalDashboard): return UserDefaults.standard.object(forKey: RemoteDashboard.preferenceKey) != nil
        default: return true
        }
    }

    private func isDashboardURL(_ url: URL?) -> Bool {
        guard let url = url, let dashboard = dashboard,
              url.scheme?.lowercased() == dashboard.scheme,
              url.host?.lowercased() == dashboard.host, url.user == nil, url.password == nil else { return false }
        if isRemote { return (url.port ?? 443) == (dashboard.port ?? 443) }
        return url.port == dashboard.port
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame, isDashboardURL(frame.request.url), let window = window else {
            completionHandler(nil)
            return
        }
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.message = "실패 사진은 JPG, PNG, WebP로, 사용량은 3MF로 선택하세요."
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let file = panel.url, ["3mf", "jpg", "jpeg", "png", "webp"].contains(file.pathExtension.lowercased()) else {
                completionHandler(nil)
                return
            }
            completionHandler([file])
        }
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
        if isRemote && !userLink && action.targetFrame?.isMainFrame == true {
            showStatus("원격 모니터가 설정된 주소에서 응답하지 않습니다. 연결 메뉴에서 주소를 확인해 주세요.")
        } else if !isRemote && userLink && url.absoluteString == "https://open-meteo.com/en/docs" {
            NSWorkspace.shared.open(url)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard response.isForMainFrame, isDashboardURL(response.response.url) else {
            decisionHandler(.cancel)
            return
        }
        if isRemote, let http = response.response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            decisionHandler(.cancel)
            if http.statusCode == 403 {
                showStatus("원격 모니터의 접근 권한을 확인해 주세요. Tailscale에 같은 계정으로 연결한 뒤 ⌘R을 누르세요.")
            } else {
                showStatus("원격 모니터가 응답하지 않습니다. (HTTP \(http.statusCode)) ⌘R로 다시 시도해 주세요.")
            }
            return
        }
        decisionHandler(.allow)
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
        if failure.domain == "WebKitErrorDomain" && failure.code == 102 && (isRemote || !webView.isHidden) { return }
        if dashboard != nil {
            showStatus(isRemote
                       ? "연결할 수 없습니다. 이 Mac에서 Tailscale을 켜고 집 서버가 온라인인지 확인한 뒤 ⌘R을 누르세요."
                       : "대시보드를 불러올 수 없습니다. ⌘R로 다시 시도해 주세요.")
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if dashboard != nil { showStatus("대시보드 화면이 종료됐습니다. ⌘R로 다시 시도해 주세요.") }
    }
}
