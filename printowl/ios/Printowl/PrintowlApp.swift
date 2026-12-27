import SwiftUI
import PhotosUI
import UIKit
import UserNotifications

@main
struct PrintowlApp: App {
    @UIApplicationDelegateAdaptor(NotificationDelegate.self) private var notificationDelegate

    var body: some Scene {
        WindowGroup {
            PrinterRoot()
                .environmentObject(notificationDelegate.nativeAlerts)
                .preferredColorScheme(.dark)
        }
    }
}

@MainActor
final class NotificationDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    let nativeAlerts = NativeAlerts()

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        nativeAlerts.didRegister(token: deviceToken)
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        nativeAlerts.didFail(error)
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }
}

@MainActor
final class NativeAlerts: ObservableObject {
    private static let addressKey = "NativePushServerAddress"
    private static let idKey = "NativePushRegistrationID"

    @Published private(set) var registeredAddress = UserDefaults.standard.string(forKey: addressKey)
    @Published private(set) var busy = false
    @Published private(set) var message: String?

    private var pending: (PrinterMonitor, MonitorEndpoint)?
    private var registrationTimeout: Task<Void, Never>?

    private var registrationID: UUID {
        if let value = UserDefaults.standard.string(forKey: Self.idKey), let id = UUID(uuidString: value) { return id }
        let id = UUID()
        UserDefaults.standard.set(id.uuidString, forKey: Self.idKey)
        return id
    }

    func enable(at endpoint: MonitorEndpoint, monitor: PrinterMonitor) async {
        guard !busy, registeredAddress == nil || registeredAddress == endpoint.address else { return }
        busy = true
        message = nil
        do {
            guard try await monitor.nativePushIsConfigured(at: endpoint) else {
                message = "이 서버에 Apple 푸시 설정이 필요합니다."
                busy = false
                return
            }
            guard try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) else {
                message = "iPhone 설정에서 printowl 알림을 허용하세요."
                busy = false
                return
            }
            register(monitor, at: endpoint)
        } catch {
            message = "푸시 설정을 확인할 수 없습니다. Tailscale 연결을 확인하세요."
            busy = false
        }
    }

    func refreshRegistration(monitor: PrinterMonitor) async {
        guard !busy, let registeredAddress, let endpoint = MonitorEndpoint(registeredAddress) else { return }
        let permission = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
        guard !Task.isCancelled, !busy, self.registeredAddress == registeredAddress else { return }
        guard [.authorized, .provisional, .ephemeral].contains(permission) else {
            message = "iPhone 설정에서 printowl 알림을 허용하세요."
            return
        }
        busy = true
        register(monitor, at: endpoint)
    }

    private func register(_ monitor: PrinterMonitor, at endpoint: MonitorEndpoint) {
        pending = (monitor, endpoint)
        message = "iPhone을 등록하는 중입니다."
        UIApplication.shared.registerForRemoteNotifications()
        registrationTimeout = Task { [weak self] in
            try? await Task.sleep(for: .seconds(15))
            guard !Task.isCancelled, let self, pending != nil else { return }
            pending = nil
            busy = false
            message = "Apple 푸시 연결을 확인하지 못했습니다. 알림 켜기를 다시 시도하세요."
        }
    }

    func didRegister(token: Data) {
        guard let (monitor, endpoint) = pending else { return }
        pending = nil
        registrationTimeout?.cancel()
        Task {
            defer { busy = false }
            do {
                try await monitor.changeNativePush(.register, registrationID: registrationID, endpoint: endpoint, token: token)
                UserDefaults.standard.set(endpoint.address, forKey: Self.addressKey)
                registeredAddress = endpoint.address
                message = "이 iPhone을 등록했습니다. 테스트 알림으로 수신을 확인하세요."
            } catch MonitorError.httpStatus(409) {
                message = "서버에 이미 다른 iPhone이 등록되어 있습니다."
            } catch {
                message = "서버에 iPhone을 등록하지 못했습니다. 연결과 푸시 설정을 확인하세요."
            }
        }
    }

    func didFail(_ error: Error) {
        guard pending != nil else { return }
        pending = nil
        registrationTimeout?.cancel()
        busy = false
        message = error.localizedDescription.localizedCaseInsensitiveContains("aps-environment")
            ? "이 앱의 개발용 서명에 Apple 푸시 권한이 없습니다."
            : "Apple 푸시에 등록하지 못했습니다. 앱 서명과 인터넷 연결을 확인하세요."
    }

    func sendTest(monitor: PrinterMonitor) async {
        guard !busy, let registeredAddress, let endpoint = MonitorEndpoint(registeredAddress) else { return }
        busy = true
        message = "테스트 알림을 요청했습니다. 지금 화면을 잠글 수 있습니다."
        defer { busy = false }
        do {
            try await monitor.changeNativePush(.test, registrationID: registrationID, endpoint: endpoint)
            message = "Apple이 시험 발송을 접수했습니다. 잠금 화면이나 알림 센터에서 수신을 확인하세요."
        } catch {
            message = "시험 발송을 확인하지 못했습니다. 앱과 서버의 푸시 설정을 확인하세요."
        }
    }

    func disable(monitor: PrinterMonitor) async {
        guard !busy, let registeredAddress, let endpoint = MonitorEndpoint(registeredAddress) else { return }
        busy = true
        defer { busy = false }
        do {
            try await monitor.changeNativePush(.unregister, registrationID: registrationID, endpoint: endpoint)
            UIApplication.shared.unregisterForRemoteNotifications()
            UserDefaults.standard.removeObject(forKey: Self.addressKey)
            self.registeredAddress = nil
            message = "이 iPhone의 잠금 화면 알림을 껐습니다."
        } catch {
            message = "서버의 등록 해제를 확인하지 못했습니다. 연결을 확인하고 다시 시도하세요."
        }
    }
}

private struct PrinterRoot: View {
    @Environment(\.scenePhase) private var phase
    @AppStorage("ServerAddress") private var address = ""
    @StateObject private var directory = PrinterMonitor()
    @State private var choices: [PrinterChoice] = []
    @State private var selection = "main"
    @State private var loadedAddress = ""

    var body: some View {
        let sameServer = loadedAddress == address
        let active = sameServer ? selection : "main"
        MonitorScreen(printerID: active, choices: sameServer ? choices : [], selection: $selection)
            .id(address + "|" + active)
            .task(id: address + (phase == .active ? "|active" : "|idle")) {
                if loadedAddress != address {
                    choices = []
                    selection = "main"
                    loadedAddress = address
                }
                guard phase == .active, let endpoint = MonitorEndpoint(address) else { return }
                while !Task.isCancelled {
                    do {
                        let result = try await directory.directory(endpoint)
                        guard !Task.isCancelled else { return }
                        choices = result
                    } catch MonitorError.httpStatus(404) {
                        return  // Legacy single-printer server.
                    } catch { /* Preserve the current selection while reconnecting. */ }
                    do { try await Task.sleep(for: .seconds(10)) } catch { return }
                }
            }
    }
}

private struct MonitorScreen: View {
    let printerID: String
    let choices: [PrinterChoice]
    @Binding var selection: String
    @StateObject private var monitor: PrinterMonitor

    init(printerID: String, choices: [PrinterChoice], selection: Binding<String>) {
        self.printerID = printerID
        self.choices = choices
        self._selection = selection
        self._monitor = StateObject(wrappedValue: PrinterMonitor(printerID: printerID))
    }

    @Environment(\.scenePhase) private var scenePhase
    @EnvironmentObject private var nativeAlerts: NativeAlerts
    @AppStorage("ServerAddress") private var address = ""
    @AppStorage("ForegroundNotifications") private var notifications = false
    @AppStorage("LastNotifiedIncident") private var lastNotifiedIncident = ""
    @AppStorage("SelectedSection") private var section = PrintowlSection.print
    @State private var failureChoice: PhotosPickerItem?
    @State private var showCases = false
    @State private var casePage = 0
    @State private var cases: PrinterMonitor.FailurePage?
    @State private var caseError = false
    @State private var failureMessage = ""
    @State private var savingFailure = false
    @State private var reviewCandidate: VisionAlert?
    @State private var reviewing = false
    @State private var reviewMessage: String?
    @State private var confirmedNormal: String?

    private static let accent = Color(red: 0.60, green: 0.33, blue: 1)
    private static let secondaryText = Color.white.opacity(0.66)
    private static let warning = Color(red: 1, green: 0.72, blue: 0.42)

    private struct Polling: Equatable {
        let address: String
        let active: Bool
    }

    private struct CompatibilityPolling: Equatable {
        let address: String
        let active: Bool
        let request: Int
    }

    private var snapshot: PrinterSnapshot? { monitor.response?.print }

    var body: some View {
        VStack(spacing: 0) {
            header
                .frame(maxWidth: 560)
                .padding(.horizontal, 18)
                .padding(.vertical, 10)
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if let hint = monitor.connectionHint {
                        VStack(alignment: .leading, spacing: 6) {
                            Label("원격 연결 끊김", systemImage: "wifi.slash").foregroundStyle(.orange)
                            Text(hint).font(.subheadline)
                            Text("자동으로 다시 연결합니다.").font(.caption).foregroundStyle(.secondary)
                        }.monitorCard()
                    }
                    if let alert = monitor.visionAlert {
                        alertCard(alert)
                    }
                    sectionContent
                }
                .frame(maxWidth: 560)
                .padding(.horizontal, 18)
                .padding(.top, 8)
                .padding(.bottom, 24)
                .frame(maxWidth: .infinity)
            }
            .id(section)
        }
        .background {
            LinearGradient(
                colors: [Color(red: 0.16, green: 0.16, blue: 0.18), Color(white: 0.085)],
                startPoint: .topLeading,
                endPoint: .bottomTrailing
            )
            .ignoresSafeArea()
        }
        .foregroundStyle(.white)
        .tint(Self.accent)
        .privacySensitive()
        .task(id: Polling(address: address, active: scenePhase == .active)) {
            await monitor.run(address: address, active: scenePhase == .active)
        }
        .task(id: CompatibilityPolling(address: address, active: scenePhase == .active,
                                       request: monitor.compatibilityRequest)) {
            await monitor.checkCompatibility(address: address, active: scenePhase == .active)
        }
        .task { await nativeAlerts.refreshRegistration(monitor: monitor) }
        .onChange(of: PushReceipt.matchingAddress(selected: address, registered: nativeAlerts.registeredAddress),
                  initial: true) { _, server in
            PushReceipt.setServerAddress(server)
        }
        .onChange(of: notificationKey, initial: true) {
            guard let key = notificationKey, let alert = monitor.visionAlert,
                  lastNotifiedIncident != key else { return }
            lastNotifiedIncident = key
            Task {
                let content = UNMutableNotificationContent()
                content.title = alert.title
                content.body = alert.detail
                content.sound = .default
                try? await UNUserNotificationCenter.current().add(
                    UNNotificationRequest(identifier: key, content: content, trigger: nil)
                )
            }
        }
        .onChange(of: monitor.visionAlert?.id) { reviewMessage = nil }
        .confirmationDialog("이 경고를 정상으로 기록할까요?", isPresented: Binding(
            get: { reviewCandidate != nil }, set: { if !$0 { reviewCandidate = nil } }
        ), titleVisibility: .visible, presenting: reviewCandidate) { alert in
            Button("정상으로 기록") { Task { await markNormal(alert) } }
            Button("돌아가기", role: .cancel) {}
        } message: { alert in
            Text(alert.example == "pending"
                 ? "이 경고의 알림을 종료하고 판독 사진 한 장을 집 서버에 정상 예시로 저장합니다."
                 : "현재 경고의 반복 알림을 종료합니다.")
        }
    }

    private var notificationKey: String? {
        guard notifications, scenePhase == .active, let alert = monitor.visionAlert,
              nativeAlerts.registeredAddress != MonitorEndpoint(address)?.address,
              alert.reviewedNormal != true, confirmedNormal != alert.id else { return nil }
        if let number = alert.reminderNumber { return "\(address)|\(alert.id)|\(number)" }
        return alert.reviewedNormal == nil ? "\(address)|\(alert.id)" : nil
    }

    @ViewBuilder
    private var sectionContent: some View {
        switch section {
        case .print:
            if monitor.connection == .unconfigured {
                setupCard
            } else {
                if monitor.compatibility == .outdated {
                    ServerUpdateNotice(section: .print, address: address,
                                       checking: monitor.checkingCompatibility) {
                        monitor.requestCompatibilityCheck()
                    }
                }
                progressCard
                cameraCard
                visionCard
                if monitor.statusIsCurrent && ["PRINTING", "PAUSED"].contains(snapshot?.jobState ?? "") {
                    filamentCard
                }
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 12) {
                        temperatureCard("노즐", value: snapshot?.nozzleC, target: snapshot?.nozzleTargetC)
                        temperatureCard("베드", value: snapshot?.bedC, target: snapshot?.bedTargetC)
                    }
                    VStack(spacing: 12) {
                        temperatureCard("노즐", value: snapshot?.nozzleC, target: snapshot?.nozzleTargetC)
                        temperatureCard("베드", value: snapshot?.bedC, target: snapshot?.bedTargetC)
                    }
                }
            }
        case .settings:
            ConnectionSettings(address: $address, notifications: $notifications, monitor: monitor)
        default:
            if MonitorEndpoint(address) == nil {
                setupCard
            } else {
                SectionPanel(section: section, address: address, active: scenePhase == .active, monitor: monitor,
                             compatibility: monitor.compatibility,
                             checkingCompatibility: monitor.checkingCompatibility)
            }
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Image("Owl")
                .resizable()
                .scaledToFit()
                .frame(width: 46, height: 46)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text("printowl")
                    .font(.title2.weight(.bold))
                    .accessibilityAddTraits(.isHeader)
                if choices.count > 1 || printerID != "main" {
                    Menu {
                        ForEach(choices) { printer in
                            Button { selection = printer.id } label: {
                                Label(printer.title, systemImage: printer.id == printerID ? "checkmark" : "printer")
                            }
                        }
                    } label: {
                        HStack(spacing: 5) {
                            Text(choices.first { $0.id == printerID }?.name ?? "등록 해제됨").lineLimit(1)
                            Image(systemName: "chevron.down")
                        }
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(Color(red: 0.82, green: 0.69, blue: 1))
                    }
                    .accessibilityLabel("프린터 선택")
                } else {
                    Text("Bambu Lab P1S")
                        .font(.subheadline)
                        .foregroundStyle(Self.secondaryText)
                }
            }
            Spacer(minLength: 10)
            Menu {
                ForEach(PrintowlSection.allCases) { menuItem in
                    Button {
                        section = menuItem
                    } label: {
                        Label(menuItem.title, systemImage: menuItem == section ? "checkmark" : menuItem.symbol)
                    }
                    .accessibilityAddTraits(menuItem == section ? .isSelected : [])
                }
            } label: {
                HStack(spacing: 8) {
                    Text(section.title)
                        .font(.footnote.weight(.semibold))
                        .multilineTextAlignment(.trailing)
                    Image(systemName: "line.3.horizontal")
                        .font(.footnote.weight(.semibold))
                        .accessibilityHidden(true)
                }
                .padding(.horizontal, 12)
                .frame(minHeight: 44)
                .background(.white.opacity(0.08), in: .rect(cornerRadius: 12))
            }
            .menuOrder(.fixed)
            .accessibilityLabel("메뉴, \(section.title)")
            .foregroundStyle(.white)
        }
    }

    private var setupCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("P1S에 연결")
                .font(.headline)
            Text("집 서버의 printowl Tailscale HTTPS 주소를 입력하세요.")
                .foregroundStyle(Self.secondaryText)
            Button("연결 설정") { section = .settings }
                .buttonStyle(.bordered)
        }
        .monitorCard()
    }

    private var progressCard: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top) {
                Text(snapshot?.jobName ?? "출력")
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                badge(monitor.connection.label, active: monitor.connection == .connected)
            }
            Text(monitor.statusIsCurrent ? (snapshot?.jobLabel ?? "출력 상태 확인 중") : statusUnavailable)
                .font(.subheadline)
                .foregroundStyle(Self.secondaryText)
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .bottom, spacing: 12) {
                    percentage
                    Spacer(minLength: 10)
                    remaining
                }
                VStack(alignment: .leading, spacing: 8) {
                    percentage
                    remaining
                }
            }
            if let value = snapshot?.progressPct, (0...100).contains(value) {
                ProgressView(value: value, total: 100)
                    .tint(monitor.statusIsCurrent ? Self.accent : Self.secondaryText)
                    .accessibilityLabel(monitor.statusIsCurrent ? "출력 진행률" : "마지막 수신 진행률")
            }
            if let layer = snapshot?.layer {
                Text("레이어 \(layer.formatted(.number.precision(.fractionLength(0)))) / \(integer(snapshot?.totalLayers))")
                    .font(.footnote)
                    .monospacedDigit()
                    .foregroundStyle(Self.secondaryText)
            }
            if let time = displayTime(snapshot?.statusReceivedAt) {
                Text("상태 수신 \(time)")
                    .font(.footnote)
                    .foregroundStyle(Self.secondaryText)
            }
        }
        .monitorCard()
    }

    private var percentage: some View {
        Text(snapshot?.progressPct.map { "\($0.formatted(.number.precision(.fractionLength(0...1))))%" } ?? "—")
            .font(.system(.largeTitle, design: .rounded, weight: .bold))
            .monospacedDigit()
            .foregroundStyle(monitor.statusIsCurrent ? .white : Self.secondaryText)
    }

    private var remaining: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("남은 시간")
                .font(.caption)
                .foregroundStyle(Self.secondaryText)
            Text(remainingTime)
                .font(.headline)
                .monospacedDigit()
        }
    }

    @MainActor
    private func registerFailure(_ image: UIImage?, choice: PhotosPickerItem? = nil) async {
        guard !savingFailure, let endpoint = MonitorEndpoint(address) else { return }
        savingFailure = true
        failureMessage = "저장 중…"
        defer { savingFailure = false; failureChoice = nil }
        do {
            var source = image
            if let choice, let bytes = try await choice.loadTransferable(type: Data.self) {
                source = UIImage(data: bytes)
            }
            guard let source, endpoint.address == MonitorEndpoint(address)?.address, !Task.isCancelled else {
                throw MonitorError.invalidResponse
            }
            failureMessage = try await monitor.saveFailure(source, endpoint: endpoint)
        } catch MonitorError.httpStatus(let status) where [404, 405].contains(status) {
            failureMessage = "집 서버 업데이트 후 다시 시도하세요."
        } catch {
            failureMessage = "등록하지 못했습니다. 사진과 서버 연결을 확인하세요."
        }
    }

    private var caseLibrary: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 16) {
                    if let cases {
                        if cases.count == 0 {
                            Text("아직 등록한 실패사례가 없습니다.")
                        } else {
                            Text("총 \(cases.count)장 · 최신순").foregroundStyle(.secondary)
                            ForEach(cases.items.indices, id: \.self) { index in
                                let item = cases.items[index]
                                VStack(alignment: .leading) {
                                    if let photo = UIImage(data: item.photo) {
                                        Image(uiImage: photo).resizable().scaledToFit()
                                            .clipShape(.rect(cornerRadius: 12))
                                    }
                                    if let date = ISO8601DateFormatter().date(from: item.saved) {
                                        Text(date.formatted(date: .abbreviated, time: .standard)).font(.caption)
                                    }
                                }
                            }
                            HStack {
                                Button("이전") { casePage -= 1 }.disabled(casePage == 0)
                                Spacer()
                                Text("\(casePage + 1) / \((cases.count + 3) / 4)")
                                Spacer()
                                Button("다음") { casePage += 1 }.disabled((casePage + 1) * 4 >= cases.count)
                            }
                        }
                    } else if caseError {
                        Text("목록을 불러오지 못했습니다. 서버 연결과 버전을 확인하세요.")
                    } else { ProgressView() }
                }.padding()
            }
            .id(casePage)
            .navigationTitle("실패사례 목록")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("닫기") { showCases = false } }
            .task(id: casePage) {
                cases = nil
                caseError = false
                do {
                    guard let endpoint = MonitorEndpoint(address) else { throw MonitorError.invalidResponse }
                    let result = try await monitor.failurePage(casePage, endpoint: endpoint)
                    guard !Task.isCancelled, endpoint.address == MonitorEndpoint(address)?.address else { return }
                    cases = result
                } catch { if !Task.isCancelled { caseError = true } }
            }
        }
    }

    private var cameraCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .center) {
                Text("P1S 카메라")
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                badge(cameraStatus, active: monitor.image != nil && !monitor.frameLoadingFailed)
            }
            Color.black.opacity(0.26)
                .aspectRatio(16 / 9, contentMode: .fit)
                .overlay {
                    if let image = monitor.image {
                        Image(uiImage: image)
                            .resizable()
                            .scaledToFit()
                            .accessibilityLabel("마지막으로 수신한 P1S 카메라 영상")
                    } else {
                        Image(systemName: "video.slash")
                            .font(.title2)
                            .foregroundStyle(Self.secondaryText)
                            .accessibilityHidden(true)
                    }
                }
                .clipShape(.rect(cornerRadius: 12))
            DisclosureGroup("실패사례 등록하기") {
                VStack(alignment: .leading, spacing: 10) {
                    Text("선택한 사진을 이 프린터의 실패 사례로 집 서버에 저장합니다. 최근 300장까지 보관합니다.")
                        .font(.footnote).foregroundStyle(.secondary)
                    Button("현재 화면 등록") {
                        let photo = monitor.image
                        Task { await registerFailure(photo) }
                    }.disabled(monitor.image == nil || monitor.frameLoadingFailed)
                    PhotosPicker(selection: $failureChoice, matching: .images) { Text("사진 선택 후 등록") }
                        .onChange(of: failureChoice) { _, next in
                            if let next { Task { await registerFailure(nil, choice: next) } }
                        }
                }.disabled(savingFailure).padding(.top, 6)
            }
            Button { casePage = 0; cases = nil; showCases = true } label: {
                Label("실패사례 목록", systemImage: "photo.stack")
            }.sheet(isPresented: $showCases, onDismiss: { cases = nil }) { caseLibrary }
            if !failureMessage.isEmpty { Text(failureMessage).font(.footnote) }
            if let time = displayTime(monitor.frameReceivedAt ?? snapshot?.camera.receivedAt) {
                Text("카메라 프레임 수신 \(time)")
                    .font(.footnote)
                    .foregroundStyle(Self.secondaryText)
            }
        }
        .monitorCard()
    }

    private var visionCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("출력 감시")
                .font(.headline)
                .accessibilityAddTraits(.isHeader)
            Text(monitor.connection == .connected
                 ? (monitor.response?.vision.stateLabel ?? "자동 감시 상태 확인 중") : "자동 감시 상태 확인 불가")
                .foregroundStyle(Self.secondaryText)
                .font(.subheadline)
            if monitor.connection == .connected, let status = monitor.response?.vision.recording {
                Label(status, systemImage: "video").font(.footnote)
                    .foregroundStyle(status == "녹화 중" ? Color.mint : Color.orange)
            }
            Text("엉킴·들뜸·이탈은 카메라로도 확인하세요.")
                .foregroundStyle(Self.secondaryText).font(.caption)
        }
        .monitorCard()
    }

    private func alertCard(_ alert: VisionAlert) -> some View {
        let normal = alert.reviewedNormal == true || confirmedNormal == alert.id
        return VStack(alignment: .leading, spacing: 10) {
            if normal {
                Label("사용자가 정상으로 확인함", systemImage: "checkmark.circle")
                    .font(.headline)
                    .foregroundStyle(Self.accent)
                if alert.reviewedNormal == true, let notice = alert.notice {
                    Text(notice).font(.footnote)
                }
            } else {
                Label(alert.title, systemImage: "exclamationmark.triangle.fill")
                    .font(.headline)
                    .foregroundStyle(Self.warning)
                Text(alert.detail).font(.subheadline)
                if let time = displayTime(alert.receivedAt) {
                    Text("판독 프레임 수신 \(time)").font(.footnote).foregroundStyle(.secondary)
                }
                if let count = alert.sentReminders {
                    Text("알림 발송 \(count)/6").font(.footnote).foregroundStyle(.secondary)
                }
                if let seconds = alert.remainingSeconds, seconds > 0, alert.pauseOutcome == nil {
                    ProgressView(value: Double(1800 - seconds), total: 1800)
                        .tint(Self.warning)
                    Text(String(format: "30분까지 %02d:%02d · 5분 간격, 최대 6회", seconds / 60, seconds % 60))
                        .font(.footnote.monospacedDigit())
                }
                if let notice = alert.notice {
                    Text(notice).font(.footnote).foregroundStyle(Self.warning)
                } else if alert.pauseBlockers?.contains("control_unverified") == true {
                    Text("자동 일시정지 꺼짐 · P1S 제어 확인 필요").font(.footnote)
                }
                if alert.example == "pending" {
                    ReviewPhoto(monitor: monitor, address: address, incident: alert.id).id(alert.id)
                }
                if alert.reviewedNormal != nil {
                    Button("정상으로 표시") { reviewCandidate = alert }
                        .buttonStyle(.bordered)
                        .disabled(reviewing)
                }
            }
            if let reviewMessage { Text(reviewMessage).font(.footnote).foregroundStyle(.secondary) }
        }
        .monitorCard(fill: normal ? Self.accent.opacity(0.09) : Self.warning.opacity(0.09))
    }

    private func markNormal(_ alert: VisionAlert) async {
        guard let endpoint = MonitorEndpoint(address), !reviewing else { return }
        reviewing = true
        reviewMessage = nil
        defer { reviewing = false }
        do {
            try await monitor.markNormal(alert.id, endpoint: endpoint)
            confirmedNormal = alert.id
            reviewMessage = "정상 확인을 저장했습니다."
        } catch MonitorError.httpStatus(409) {
            reviewMessage = "출력이나 경고가 바뀌었습니다. 최신 상태를 확인하세요."
        } catch {
            reviewMessage = "정상 확인을 저장하지 못했습니다. 연결을 확인하고 다시 시도하세요."
        }
    }

    private var filamentCard: some View {
        let filament = snapshot?.filament
        let settings = snapshot?.printSettings
        return VStack(alignment: .leading, spacing: 7) {
            Text("공급 중인 필라멘트").font(.headline).accessibilityAddTraits(.isHeader)
            Text(filament?.supply ?? "미수신").font(.subheadline.weight(.semibold))
            if let material = filament?.material { Text(material).font(.subheadline) }
            if let color = filament?.colorHex { Text("색상 #\(color)").font(.footnote).foregroundStyle(.secondary) }
            Text("P1S 출력 설정").font(.subheadline.weight(.semibold)).padding(.top, 5)
            Text("노즐 목표 \(temperature(settings?.nozzleTargetC)) · 베드 목표 \(temperature(settings?.bedTargetC))")
                .font(.subheadline)
            Text("속도 \(settings?.speedLabel ?? "미수신") · 슬라이서 필라멘트 프로필 미수신")
                .font(.footnote).foregroundStyle(.secondary)
        }
        .monitorCard()
    }

    private func temperatureCard(_ name: String, value: Double?, target: Double?) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(name)
                .font(.caption.weight(.semibold))
                .foregroundStyle(Self.secondaryText)
            Text(temperature(value))
                .font(.title3.weight(.semibold))
                .monospacedDigit()
            if target != nil {
                Text("목표 \(temperature(target))")
                    .font(.caption)
                    .foregroundStyle(Self.secondaryText)
            }
        }
        .monitorCard()
        .foregroundStyle(monitor.statusIsCurrent ? .white : Self.secondaryText)
    }

    private func badge(_ label: String, active: Bool) -> some View {
        Text(label)
            .font(.caption.weight(.semibold))
            .multilineTextAlignment(.trailing)
            .foregroundStyle(active ? Color(red: 0.82, green: 0.69, blue: 1) : Self.secondaryText)
            .padding(.horizontal, 9)
            .padding(.vertical, 6)
            .background((active ? Self.accent : .white).opacity(0.14), in: Capsule())
    }

    private var statusUnavailable: String {
        snapshot?.statusReceivedAt == nil ? "프린터 상태 수신 대기 중" : "마지막 수신 상태 · 갱신 지연"
    }

    private var cameraStatus: String {
        guard monitor.connection == .connected else { return "카메라 연결 확인 중" }
        if monitor.frameLoadingFailed { return monitor.image == nil ? "카메라 프레임 수신 실패" : "새 프레임 수신 대기" }
        if monitor.image != nil { return "카메라 수신 중" }
        if snapshot?.camera.currentFrame != nil { return "카메라 프레임 불러오는 중" }
        return snapshot?.camera.statusLabel ?? "카메라 수신 대기 중"
    }

    private var remainingTime: String {
        guard monitor.statusIsCurrent, let value = snapshot?.remainingMin, value >= 0 else { return "—" }
        if value < 60 { return "\(integer(value))분" }
        let hours = (value / 60).rounded(.down)
        let minutes = value.truncatingRemainder(dividingBy: 60).rounded(.down)
        return "\(integer(hours))시간 \(integer(minutes))분"
    }

    private func integer(_ value: Double?) -> String {
        value?.formatted(.number.precision(.fractionLength(0))) ?? "—"
    }

    private func temperature(_ value: Double?) -> String {
        value.map { "\($0.formatted(.number.precision(.fractionLength(0...1)))) °C" } ?? "—"
    }

    private func displayTime(_ value: String?) -> String? {
        guard let value else { return nil }
        let precise = ISO8601DateFormatter()
        precise.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        guard let date = precise.date(from: value) ?? ISO8601DateFormatter().date(from: value) else { return nil }
        return date.formatted(date: .numeric, time: .standard)
    }
}

private struct ReviewPhoto: View {
    let monitor: PrinterMonitor
    let address: String
    let incident: String
    @State private var photo: UIImage?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let photo {
                Image(uiImage: photo).resizable().scaledToFit()
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                    .accessibilityLabel("경고를 확정한 사진")
                Text("경고 판독 사진 · 정상 확인 시 다음 판독의 비교 예시로 사용합니다.")
            } else if failed {
                Text("경고 사진을 불러오지 못했습니다. 현재 영상을 확인하세요.")
            } else {
                ProgressView("경고 사진 불러오는 중")
            }
        }
        .font(.footnote)
        .task(id: incident) {
            guard let endpoint = MonitorEndpoint(address) else { return }
            do {
                let image = try await monitor.reviewPhoto(incident, endpoint: endpoint)
                if !Task.isCancelled { photo = image }
            } catch { failed = true }
        }
    }
}

private struct SectionPanel: View {
    let section: PrintowlSection
    let address: String
    let active: Bool
    let monitor: PrinterMonitor
    let compatibility: ServerCompatibility
    let checkingCompatibility: Bool

    @State private var cards: [ReadOnlySection.Card]?
    @State private var receivedAt: Date?
    @State private var problem: String?
    @State private var selectedMonth: String?
    @State private var serverMonth: String?
    @State private var months: [String] = []
    @State private var page = 1
    @State private var actualPage = 1
    @State private var pageCount = 1
    @State private var addingSpool = false
    @State private var editingHours = false
    @State private var hasHourBaseline = false
    @State private var recordsByID: [Int: MaintenanceRecord] = [:]
    @State private var recordEditor: RecordEditorTarget?
    @State private var revision = 0

    private struct RecordEditorTarget: Identifiable {
        let record: MaintenanceRecord?

        var id: Int { record?.id ?? 0 }
    }

    private struct Reading: Equatable {
        let address: String
        let section: PrintowlSection
        let active: Bool
        let month: String?
        let page: Int
        let revision: Int
    }

    private func supports(_ capability: ServerCapability) -> Bool {
        guard case let .supported(version) = compatibility else { return false }
        return version.capabilities.contains(capability.rawValue)
    }

    private var needsServerUpdate: Bool {
        if section == .maintenance, case .supported = compatibility {
            return !supports(.maintenanceHours) || !supports(.maintenanceEdit)
        }
        return compatibility == .outdated && [.jobs, .materials, .maintenance].contains(section)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(section.title)
                .font(.title2.weight(.bold))
                .accessibilityAddTraits(.isHeader)
            if needsServerUpdate {
                ServerUpdateNotice(section: section, address: address, checking: checkingCompatibility) {
                    monitor.requestCompatibilityCheck()
                }
            }
            if section == .materials {
                Button { addingSpool = true } label: { Label("스풀 등록", systemImage: "plus") }
                    .buttonStyle(.borderedProminent)
            }
            if section == .materials || section == .maintenance {
                SupplyPanel(monitor: monitor, section: section, address: address, active: active) { revision += 1 }
                    .id("\(address)/\(section.rawValue)/\(revision)")
            }
            if section == .jobs, !months.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 8) {
                        ForEach(months, id: \.self) { month in
                            let selected = (cards == nil ? selectedMonth ?? serverMonth : serverMonth) == month
                            Button {
                                selectedMonth = month
                                page = 1
                            } label: {
                                Text(monthLabel(month)).padding(.horizontal, 5)
                            }
                            .buttonStyle(.bordered)
                            .tint(selected ? .purple : .secondary)
                            .accessibilityAddTraits(selected ? .isSelected : [])
                        }
                    }
                }
                .scrollIndicators(.hidden)
            }
            if let problem {
                VStack(alignment: .leading, spacing: 8) {
                    Label(problem, systemImage: "exclamationmark.circle")
                        .font(.subheadline.weight(.semibold))
                    if let receivedAt {
                        Text("마지막 조회 \(receivedAt.formatted(date: .numeric, time: .standard))")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
                .monitorCard()
            } else if cards == nil {
                ProgressView("\(section.title) 불러오는 중")
                    .monitorCard()
            }
            if let cards, cards.isEmpty {
                Text("표시할 데이터가 없습니다.")
                    .foregroundStyle(.secondary)
                    .monitorCard()
            }
            ForEach(Array((cards ?? []).enumerated()), id: \.offset) { index, card in
                cardView(card, showsHoursEditor: section == .maintenance && index == 0 && supports(.maintenanceHours))
                if section == .maintenance, index == 0, supports(.maintenanceEdit) {
                    Button { recordEditor = RecordEditorTarget(record: nil) } label: {
                        Label("정비 기록 추가", systemImage: "plus")
                    }
                    .buttonStyle(.borderedProminent)
                }
            }
            if section == .jobs, pageCount > 1, cards != nil {
                HStack {
                    Button("이전 기록") { changePage(actualPage - 1) }.disabled(actualPage == 1)
                    Spacer()
                    Text("\(actualPage) / \(pageCount)").monospacedDigit().foregroundStyle(.secondary)
                    Spacer()
                    Button("다음 기록") { changePage(actualPage + 1) }.disabled(actualPage == pageCount)
                }
                .buttonStyle(.bordered)
            }
        }
        .task(id: Reading(address: address, section: section, active: active, month: selectedMonth, page: page,
                          revision: revision)) {
            await read()
        }
        .sheet(isPresented: $addingSpool) {
            SpoolRegistration(address: address, monitor: monitor) { revision += 1 }
        }
        .sheet(isPresented: $editingHours) {
            MaintenanceHourEditor(address: address, monitor: monitor) { revision += 1 }
        }
        .sheet(item: $recordEditor) { target in
            MaintenanceRecordEditor(address: address, monitor: monitor, initialRecord: target.record) { revision += 1 }
        }
    }

    private func changePage(_ target: Int) {
        selectedMonth = selectedMonth ?? serverMonth
        page = target
    }

    private func monthLabel(_ month: String) -> String {
        let pieces = month.split(separator: "-")
        guard pieces.count == 2, let number = Int(pieces[1]) else { return "날짜 미상" }
        return "\(pieces[0])년 \(number)월"
    }

    private func cardView(_ card: ReadOnlySection.Card, showsHoursEditor: Bool) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(card.title)
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                if let status = card.status {
                    Text(status)
                        .font(.caption.weight(.semibold))
                        .multilineTextAlignment(.trailing)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 6)
                        .foregroundStyle(toneColor(card.tone))
                        .background(toneColor(card.tone).opacity(0.12), in: Capsule())
                }
            }
            ForEach(Array(card.rows.enumerated()), id: \.offset) { _, row in
                HStack(alignment: .top, spacing: 8) {
                    ViewThatFits(in: .horizontal) {
                        HStack(alignment: .firstTextBaseline) {
                            Text(row.label)
                                .foregroundStyle(.secondary)
                                .fixedSize()
                            Spacer(minLength: 12)
                            Text(row.value)
                                .fixedSize()
                        }
                        VStack(alignment: .leading, spacing: 4) {
                            Text(row.label).foregroundStyle(.secondary)
                            Text(row.value)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityElement(children: .combine)
                    if supports(.maintenanceEdit), let id = row.recordID, let record = recordsByID[id] {
                        Button("수정") { recordEditor = RecordEditorTarget(record: record) }
                            .buttonStyle(.bordered)
                            .accessibilityLabel("\(record.fields.part) \(row.label) 기록 수정")
                    }
                }
                .font(.subheadline)
            }
            ForEach(Array(card.notes.enumerated()), id: \.offset) { _, note in
                Text(note)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if showsHoursEditor {
                Button { editingHours = true } label: {
                    Label(hasHourBaseline ? "사용시간 수정" : "사용시간 입력", systemImage: "pencil")
                }
                .buttonStyle(.bordered)
            }
        }
        .monitorCard()
    }

    private func toneColor(_ tone: String?) -> Color {
        switch tone {
        case "ok": return Color(red: 0.82, green: 0.69, blue: 1)
        case "warn": return Color(red: 1, green: 0.72, blue: 0.42)
        case "bad": return Color(red: 1, green: 0.63, blue: 0.63)
        default: return .white.opacity(0.7)
        }
    }

    @MainActor
    private func read() async {
        guard !Task.isCancelled else { return }
        cards = nil
        receivedAt = nil
        problem = nil
        guard active, let endpoint = MonitorEndpoint(address) else { return }
        while !Task.isCancelled {
            do {
                let result = try await monitor.readSection(section, endpoint: endpoint, month: selectedMonth, page: page)
                guard !Task.isCancelled else { return }
                cards = result.cards
                hasHourBaseline = result.baseline != nil
                recordsByID = Dictionary((result.maintenanceRecords ?? []).map { ($0.id, $0) },
                                         uniquingKeysWith: { first, _ in first })
                months = result.months ?? []
                serverMonth = result.selectedMonth
                actualPage = result.page ?? 1
                pageCount = result.pageCount ?? 1
                receivedAt = .now
                problem = nil
            } catch {
                guard !Task.isCancelled else { return }
                problem = failureMessage(error)
            }
            try? await Task.sleep(for: .seconds(10))
        }
    }

    private func failureMessage(_ error: Error) -> String {
        if let failure = error as? MonitorError {
            switch failure {
            case .httpStatus(401), .httpStatus(403):
                cards = nil
                receivedAt = nil
                return "Tailscale 로그인과 printowl 접근 권한을 확인하세요."
            case .httpStatus(404):
                return "서버의 printowl에서 이 화면을 열 수 없습니다."
            case .invalidResponse:
                return "서버에서 받은 화면 데이터를 확인할 수 없습니다."
            default:
                break
            }
        }
        return cards == nil ? "printowl 서버 연결을 확인하세요." : "갱신에 실패해 마지막 조회를 표시합니다."
    }
}

private enum MaintenanceDate {
    static let timeZone = TimeZone(identifier: "Asia/Seoul") ?? .gmt
    static let day = formatter("yyyy-MM-dd")
    static let time = formatter("HH:mm")

    private static func formatter(_ format: String) -> DateFormatter {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = timeZone
        formatter.dateFormat = format
        return formatter
    }
}

private struct MaintenanceHourEditor: View {
    @Environment(\.dismiss) private var dismiss
    let address: String
    let monitor: PrinterMonitor
    let completed: () -> Void

    @State private var hours = ""
    @State private var date = Date()
    @State private var source = "사용자 입력"
    @State private var expectedID: Int?
    @State private var loading = false
    @State private var ready = false
    @State private var saving = false
    @State private var problem: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("누적 사용시간 (시간)") {
                        TextField("시간 입력", text: $hours)
                            .keyboardType(.decimalPad)
                            .multilineTextAlignment(.trailing)
                    }
                    DatePicker("기준일", selection: $date, displayedComponents: .date)
                        .environment(\.timeZone, MaintenanceDate.timeZone)
                    LabeledContent("시간 출처") {
                        TextField("출처 입력", text: $source)
                            .multilineTextAlignment(.trailing)
                    }
                } footer: {
                    Text("입력한 누적 시간을 새 기준으로 저장합니다. 저장 후 관측한 출력 시간이 합산됩니다.")
                }
                .disabled(!ready || saving)
                if loading { ProgressView("현재 사용시간 불러오는 중") }
                if let problem {
                    Text(problem).foregroundStyle(.orange)
                    if !ready && !loading {
                        Button("사용시간 다시 불러오기") { Task { await load() } }
                    }
                }
            }
            .navigationTitle("장비 사용시간")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("취소", role: .cancel) { dismiss() }.disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(saving ? "저장 중" : "저장") { Task { await save() } }
                        .disabled(!ready || saving)
                }
            }
        }
        .task { await load() }
        .interactiveDismissDisabled(saving)
    }

    private func load() async {
        guard !loading, let endpoint = MonitorEndpoint(address) else { return }
        loading = true
        problem = nil
        defer { loading = false }
        do {
            let result = try await monitor.readSection(.maintenance, endpoint: endpoint)
            expectedID = result.baseline?.id
            hours = (result.usageHours?.totalHours ?? result.baseline?.hours)?
                .formatted(.number.grouping(.never).precision(.fractionLength(0...3))) ?? ""
            date = .now
            source = "사용자 입력"
            ready = true
        } catch MonitorError.httpStatus(401), MonitorError.httpStatus(403) {
            problem = "Tailscale 로그인과 정비 기록 수정 권한을 확인하세요."
        } catch {
            problem = "사용시간을 불러오지 못했습니다. printowl 서버 연결을 확인하세요."
        }
    }

    private func save() async {
        guard ready, !saving, let endpoint = MonitorEndpoint(address) else { return }
        let entry = hours.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let value = try? Double(entry, format: .number), value.isFinite, value >= 0 else {
            problem = "누적 사용시간에 0 이상의 숫자를 입력하세요."
            return
        }
        let trimmedSource = source.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...120).contains(trimmedSource.unicodeScalars.count) else {
            problem = "시간 출처를 120자 이내로 입력하세요."
            return
        }
        problem = nil
        saving = true
        defer { saving = false }
        do {
            try await monitor.saveMaintenanceHours(value, asOf: MaintenanceDate.day.string(from: date), source: trimmedSource,
                                                   expectedID: expectedID, endpoint: endpoint)
            completed()
            dismiss()
        } catch MonitorError.httpStatus(409) {
            ready = false
            problem = "다른 화면에서 사용시간이 수정됐습니다. 최신 값을 다시 불러오세요."
        } catch MonitorError.httpStatus(401), MonitorError.httpStatus(403) {
            problem = "Tailscale 로그인과 정비 기록 수정 권한을 확인하세요."
        } catch MonitorError.httpStatus(400) {
            problem = "누적 사용시간, 기준일, 출처를 확인하세요."
        } catch MonitorError.httpStatus(404), MonitorError.httpStatus(405) {
            problem = "사용시간 수정을 지원하는 printowl 서버로 업데이트하세요."
        } catch {
            problem = "저장을 확인하지 못했습니다. 서버 연결을 확인한 뒤 다시 시도하세요."
        }
    }
}

private struct MaintenanceRecordEditor: View {
    @Environment(\.dismiss) private var dismiss
    let address: String
    let monitor: PrinterMonitor
    let initialRecord: MaintenanceRecord?
    let completed: () -> Void

    @State private var record: MaintenanceRecord?
    @State private var part = ""
    @State private var kind = "점검"
    @State private var withDate = true
    @State private var withTime = false
    @State private var date = Date()
    @State private var time = Date()
    @State private var hours = ""
    @State private var source = ""
    @State private var note = ""
    @State private var ready = false
    @State private var busy = false
    @State private var problem: String?
    @State private var previousFields: MaintenanceRecordFields?
    @State private var requestID = UUID()

    private static let kinds = ["점검", "청소", "교체", "조정", "고장 대응"]

    var body: some View {
        NavigationStack {
            Form {
                Group {
                    Section("부품과 작업") {
                        LabeledContent("부품명") {
                            TextField("부품 입력", text: $part).multilineTextAlignment(.trailing)
                        }
                        Picker("작업 유형", selection: $kind) {
                            ForEach(Self.kinds, id: \.self) { Text($0) }
                            if let storedKind = record?.fields.kind, !Self.kinds.contains(storedKind) {
                                Text(storedKind).tag(storedKind)
                            }
                        }
                    }
                    Section("일시와 누적 사용시간") {
                        Toggle("작업일 입력", isOn: $withDate)
                        if withDate {
                            DatePicker("작업일", selection: $date, displayedComponents: .date)
                            Toggle("작업 시각 입력", isOn: $withTime)
                            if withTime {
                                DatePicker("작업 시각", selection: $time, displayedComponents: .hourAndMinute)
                            }
                        }
                        LabeledContent("당시 누적시간 (시간)") {
                            TextField("선택 입력", text: $hours)
                                .keyboardType(.decimalPad)
                                .multilineTextAlignment(.trailing)
                        }
                        LabeledContent("시간 출처") {
                            TextField("선택 입력", text: $source).multilineTextAlignment(.trailing)
                        }
                        .disabled(hours.isEmpty)
                    }
                    .environment(\.timeZone, MaintenanceDate.timeZone)
                    Section("메모") {
                        TextField("교체 부품이나 조치 내용", text: $note)
                    }
                }
                .disabled(!ready || busy)
                if let problem {
                    Text(problem).foregroundStyle(.orange)
                    if !ready, !busy, record != nil {
                        Button("최신 정비 기록 불러오기") { Task { await reload() } }
                    }
                }
            }
            .navigationTitle(initialRecord == nil ? "정비 기록 추가" : "정비 기록 수정")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("취소", role: .cancel) { dismiss() }.disabled(busy)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("저장") { Task { await save() } }.disabled(!ready || busy)
                }
            }
        }
        .task { fill(initialRecord) }
        .interactiveDismissDisabled(busy)
    }

    private func fill(_ incoming: MaintenanceRecord?) {
        record = incoming
        let fields = incoming?.fields ?? MaintenanceRecordFields()
        let knownDate = fields.performedOn.flatMap { MaintenanceDate.day.date(from: $0) }
        let knownTime = fields.performedTime.flatMap { MaintenanceDate.time.date(from: $0) }
        part = fields.part
        kind = fields.kind
        withDate = incoming == nil || knownDate != nil
        withTime = knownTime != nil
        date = knownDate ?? .now
        time = knownTime ?? .now
        hours = fields.hoursAt?.formatted(.number.grouping(.never).precision(.significantDigits(1...17))) ?? ""
        source = fields.hoursSource ?? ""
        note = fields.note ?? ""
        ready = true
    }

    private func reload() async {
        guard !busy, let id = record?.id, let endpoint = MonitorEndpoint(address) else { return }
        busy = true
        defer { busy = false }
        do {
            let current = try await monitor.readSection(.maintenance, endpoint: endpoint)
            guard let latest = current.maintenanceRecords?.first(where: { $0.id == id }) else {
                problem = "최신 목록에서 이 기록을 찾지 못했습니다. 정비 탭으로 돌아가 주세요."
                return
            }
            fill(latest)
            problem = nil
        } catch {
            problem = "정비 기록을 불러오지 못했습니다. printowl 서버 연결을 확인하세요."
        }
    }

    private func save() async {
        guard ready, !busy, let endpoint = MonitorEndpoint(address) else { return }
        var fields = MaintenanceRecordFields()
        fields.part = part.trimmingCharacters(in: .whitespacesAndNewlines)
        fields.kind = kind
        fields.note = optionalText(note)
        guard (1...120).contains(fields.part.unicodeScalars.count), (fields.note?.unicodeScalars.count ?? 0) <= 600 else {
            problem = "부품명은 120자, 메모는 600자 이내로 입력하세요."
            return
        }
        if let entry = optionalText(hours) {
            guard let value = try? Double(entry, format: .number), value.isFinite, value >= 0 else {
                problem = "당시 누적시간에는 0 이상의 숫자를 입력하세요."
                return
            }
            fields.hoursAt = value
            fields.hoursSource = optionalText(source)
        }
        guard (fields.hoursSource?.unicodeScalars.count ?? 0) <= 120 else {
            problem = "시간 출처를 120자 이내로 입력하세요."
            return
        }
        guard withDate || fields.hoursAt != nil else {
            problem = "작업일 또는 당시 누적시간을 입력하세요."
            return
        }
        fields.performedOn = withDate ? MaintenanceDate.day.string(from: date) : nil
        fields.performedTime = withDate && withTime ? MaintenanceDate.time.string(from: time) : nil
        if record == nil, fields != previousFields {
            previousFields = fields
            requestID = UUID()
        }
        busy = true
        problem = nil
        defer { busy = false }
        do {
            try await monitor.saveMaintenanceRecord(fields, editing: record, requestID: requestID, endpoint: endpoint)
            completed()
            dismiss()
        } catch MonitorError.httpStatus(409) where record != nil {
            ready = false
            problem = "다른 화면에서 이 기록을 수정했습니다. 최신 기록을 불러오세요."
        } catch MonitorError.httpStatus(401), MonitorError.httpStatus(403) {
            problem = "Tailscale 로그인과 정비 기록 수정 권한을 확인하세요."
        } catch MonitorError.httpStatus(400) {
            problem = "부품명, 일시, 사용시간과 메모를 확인하세요."
        } catch MonitorError.httpStatus(404), MonitorError.httpStatus(405) {
            problem = "정비 기록 수정을 지원하는 printowl 서버로 업데이트하세요."
        } catch {
            problem = "저장을 확인하지 못했습니다. 서버 연결을 확인한 뒤 다시 시도하세요."
        }
    }

    private func optionalText(_ value: String) -> String? {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
}

private struct SpoolRegistration: View {
    @Environment(\.dismiss) private var dismiss
    let address: String
    let monitor: PrinterMonitor
    let completed: () -> Void
    @State private var fields = SpoolFormFields()
    @State private var remaining = ""
    @State private var opened = false
    @State private var openedDate = Date()
    @State private var dried = false
    @State private var driedDate = Date()
    @State private var saving = false
    @State private var problem: String?
    @State private var previousFields: SpoolFormFields?
    @State private var requestID = UUID()

    var body: some View {
        NavigationStack {
            Form {
                Section("스풀 정보") {
                    TextField("제조사", text: $fields.maker)
                    TextField("제품", text: $fields.product)
                    TextField("재질", text: $fields.material)
                    TextField("색상", text: $fields.color)
                }
                Section("보관 및 잔량") {
                    Toggle("개봉일 입력", isOn: $opened)
                    if opened { DatePicker("개봉일", selection: $openedDate, displayedComponents: .date) }
                    Toggle("마지막 건조일 입력", isOn: $dried)
                    if dried { DatePicker("마지막 건조일", selection: $driedDate, displayedComponents: .date) }
                    TextField("보관 방식", text: $fields.storage)
                    TextField("잔량 (g)", text: $remaining).keyboardType(.decimalPad)
                    TextField("메모", text: $fields.note, axis: .vertical)
                }
                if let problem { Text(problem).foregroundStyle(.orange) }
            }
            .disabled(saving)
            .navigationTitle("스풀 등록")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("취소", role: .cancel) { dismiss() }.disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(saving ? "저장 중" : "저장") { Task { await save() } }.disabled(saving)
                }
            }
        }
        .interactiveDismissDisabled(saving)
    }

    private func dateString(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: date)
    }

    private func save() async {
        guard !saving, let endpoint = MonitorEndpoint(address) else { return }
        var payload = fields
        payload.openedOn = opened ? dateString(openedDate) : nil
        payload.lastDriedOn = dried ? dateString(driedDate) : nil
        let grams = remaining.trimmingCharacters(in: .whitespacesAndNewlines)
        if !grams.isEmpty {
            guard let value = try? Double(grams, format: .number), value.isFinite, value >= 0 else {
                problem = "잔량에는 0 이상의 숫자를 입력하세요."
                return
            }
            payload.remainingG = value
            payload.remainingSource = "사용자 입력"
        }
        if payload != previousFields {
            requestID = UUID()
            previousFields = payload
        }
        problem = nil
        saving = true
        defer { saving = false }
        do {
            try await monitor.registerSpool(payload, requestID: requestID, endpoint: endpoint)
            completed()
            dismiss()
        } catch MonitorError.httpStatus(400) {
            problem = "제조사, 제품, 재질, 색상 중 하나 이상을 입력하고 날짜와 잔량을 확인하세요."
        } catch MonitorError.httpStatus(405), MonitorError.httpStatus(404) {
            problem = "스풀 등록을 지원하는 printowl 서버로 업데이트하세요."
        } catch {
            problem = "저장을 확인하지 못했습니다. 연결을 확인한 뒤 같은 내용으로 다시 시도하세요."
        }
    }
}

/// Shown when the connected server predates the features used by this screen.
private struct ServerUpdateNotice: View {
    let section: PrintowlSection
    let address: String
    let checking: Bool
    let recheck: () -> Void

    private var host: String { MonitorEndpoint(address)?.host ?? "저장된 주소" }

    private var affected: String {
        switch section {
        case .print:
            return "공급 슬롯·P1S 출력 설정, 경고 정상 확인, 잠금 화면 알림은 서버를 업데이트해야 사용할 수 있습니다. 진행률과 카메라는 계속 표시합니다."
        case .jobs:
            return "월별 탭과 월 전체 기록은 서버를 업데이트해야 표시됩니다. 현재 서버가 보내는 기록은 아래에 계속 표시합니다."
        case .materials:
            return "iPhone에서 스풀 등록은 서버를 업데이트해야 저장됩니다. 현재 필라멘트 정보는 아래에 계속 표시합니다."
        case .maintenance:
            return "정비 기록과 사용시간을 수정하려면 서버를 업데이트하세요. 현재 정비 정보는 아래에서 확인할 수 있습니다."
        default:
            return "일부 기능은 서버를 업데이트해야 사용할 수 있습니다."
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("printowl 서버 업데이트 필요", systemImage: "arrow.triangle.2.circlepath")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Color(red: 1, green: 0.72, blue: 0.42))
            Text("iPhone 앱 \(AppBuild.label)이 설치돼 있습니다. \(host)의 printowl 서버를 업데이트한 뒤 다시 확인하세요.")
            Text(affected)
                .foregroundStyle(.secondary)
            Button(checking ? "확인 중" : "다시 확인", action: recheck)
                .buttonStyle(.bordered)
                .disabled(checking)
        }
        .font(.footnote)
        .monitorCard(fill: Color(red: 1, green: 0.72, blue: 0.42).opacity(0.08))
    }
}

private extension View {
    func monitorCard(fill: Color = .white.opacity(0.055)) -> some View {
        self
            .padding(15)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(fill, in: .rect(cornerRadius: 16))
            .overlay {
                RoundedRectangle(cornerRadius: 16)
                    .strokeBorder(.white.opacity(0.08))
                    .allowsHitTesting(false)
            }
    }
}

private struct ConnectionSettings: View {
    @EnvironmentObject private var nativeAlerts: NativeAlerts
    @Binding var address: String
    @Binding var notifications: Bool
    @ObservedObject var monitor: PrinterMonitor
    @State private var draft = ""
    @State private var notificationFeedback: String?
    @State private var pushAvailable = false
    @State private var pushStatus = "푸시 상태를 확인하는 중입니다."

    private var endpoint: MonitorEndpoint? { MonitorEndpoint(draft) }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("설정")
                .font(.title2.weight(.bold))
                .accessibilityAddTraits(.isHeader)
            VStack(alignment: .leading, spacing: 12) {
                Text("Tailscale HTTPS 주소")
                    .font(.headline)
                TextField("https://mac.example.ts.net", text: $draft)
                    .keyboardType(.URL)
                    .textContentType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .textFieldStyle(.roundedBorder)
                    .accessibilityLabel("Tailscale HTTPS 주소")
                if !draft.isEmpty && endpoint == nil {
                    Text("Mac에서 확인한 전체 .ts.net HTTPS 주소를 입력하세요.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                if endpoint?.address == address {
                    Label("주소 저장됨", systemImage: "checkmark.circle")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                } else {
                    Button("주소 저장") {
                        guard let endpoint else { return }
                        address = endpoint.address
                        draft = endpoint.address
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(endpoint == nil)
                }
                if !address.isEmpty {
                    Button("저장된 주소 지우기", role: .destructive) {
                        address = ""
                        draft = ""
                    }
                }
            }
            .monitorCard()
            versionCard
            VStack(alignment: .leading, spacing: 8) {
                Label("잠금 화면 알림", systemImage: "bell.badge")
                    .font(.headline)
                if let linked = nativeAlerts.registeredAddress {
                    if linked != MonitorEndpoint(address)?.address {
                        Text("알림 서버 \(linked)")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    Button("테스트 알림") { Task { await nativeAlerts.sendTest(monitor: monitor) } }
                        .buttonStyle(.bordered)
                        .disabled(nativeAlerts.busy)
                    Button("알림 끄기", role: .destructive) { Task { await nativeAlerts.disable(monitor: monitor) } }
                        .disabled(nativeAlerts.busy)
                } else if pushAvailable, let saved = MonitorEndpoint(address) {
                    Button("알림 켜기") { Task { await nativeAlerts.enable(at: saved, monitor: monitor) } }
                        .buttonStyle(.borderedProminent)
                        .disabled(nativeAlerts.busy)
                }
                Text(nativeAlerts.message ?? (nativeAlerts.registeredAddress != nil ? "이 iPhone을 등록했습니다."
                    : (monitor.compatibility == .outdated && !pushAvailable
                        ? "연결된 서버를 업데이트하면 잠금 화면 알림을 켤 수 있습니다." : pushStatus)))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .monitorCard()
            VStack(alignment: .leading, spacing: 8) {
                Toggle("앱을 보고 있을 때 시스템 알림", isOn: Binding(
                    get: { notifications },
                    set: { enabled in
                        if enabled {
                            Task { await enableNotifications() }
                        } else {
                            notifications = false
                            notificationFeedback = nil
                        }
                    }
                ))
                Text(notificationFeedback ?? "앱이 열려 있으면 출력 이상 알림을 5분 간격으로 받습니다.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .monitorCard()
        }
        .onAppear { draft = address }
        .task(id: address) { await loadPushStatus() }
    }

    private var versionCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("버전 및 호환성", systemImage: "info.circle")
                .font(.headline)
            versionRow("iPhone 앱", AppBuild.label)
            versionRow("서버", serverVersionLabel)
            Text(compatibilityDetail)
                .font(.footnote)
                .foregroundStyle(.secondary)
            if let checkedAt = monitor.compatibilityCheckedAt {
                Text("마지막 확인 \(checkedAt.formatted(date: .numeric, time: .standard))")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if MonitorEndpoint(address) != nil {
                Button(monitor.checkingCompatibility ? "확인 중" : "서버 버전 다시 확인") {
                    monitor.requestCompatibilityCheck()
                }
                .buttonStyle(.bordered)
                .disabled(monitor.checkingCompatibility)
            }
        }
        .monitorCard()
    }

    private func versionRow(_ label: String, _ value: String) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline) {
                Text(label).foregroundStyle(.secondary).fixedSize()
                Spacer(minLength: 12)
                Text(value).fixedSize()
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(label).foregroundStyle(.secondary)
                Text(value)
            }
        }
        .font(.subheadline)
        .accessibilityElement(children: .combine)
    }

    private var serverVersionLabel: String {
        switch monitor.compatibility {
        case .unconfigured: return "주소 저장 후 확인"
        case .checking: return "확인 중"
        case .supported(let server): return server.version
        case .outdated: return "이전 버전 (버전 조회 미지원)"
        case .denied: return "확인 불가 · 접근 거부"
        case .unavailable: return "확인 불가 · 연결 실패"
        case .invalidResponse: return "확인 불가 · 응답 오류"
        }
    }

    private var compatibilityDetail: String {
        let host = MonitorEndpoint(address)?.host ?? "저장된 서버"
        switch monitor.compatibility {
        case .unconfigured:
            return "서버 주소를 저장하면 앱과 서버의 호환성을 확인합니다."
        case .checking:
            return "서버 버전을 확인하는 중입니다."
        case .supported(let server):
            let missing = server.missing
            if missing.isEmpty { return "서버가 현재 앱 버전과 호환됩니다." }
            return "\(missing.map(\.title).joined(separator: ", ")) 기능을 사용하려면 \(host)의 printowl을 업데이트하세요."
        case .outdated:
            return "\(host)의 printowl 서버를 업데이트하면 월별 작업 기록, iPhone 스풀 등록과 새 출력 화면을 사용할 수 있습니다."
        case .denied:
            return "Tailscale 로그인과 printowl 접근 권한을 확인하세요."
        case .unavailable:
            return "Tailscale 연결과 서버 실행 여부를 확인하세요."
        case .invalidResponse:
            return "서버 주소와 printowl 버전 응답을 확인하세요."
        }
    }

    private func loadPushStatus() async {
        pushAvailable = false
        guard let saved = MonitorEndpoint(address) else {
            pushStatus = "푸시를 설정하려면 먼저 서버 주소를 저장하세요."
            return
        }
        pushStatus = "푸시 상태를 확인하는 중입니다."
        do {
            let configured = try await monitor.nativePushIsConfigured(at: saved)
            guard !Task.isCancelled else { return }
            pushAvailable = configured
            pushStatus = configured
                ? "이 iPhone에 출력 이상을 알립니다."
                : "잠금 화면 알림에는 Apple 푸시 권한이 포함된 앱과 서버의 APNs 설정이 필요합니다."
        } catch {
            guard !Task.isCancelled else { return }
            pushStatus = "서버의 푸시 상태를 읽지 못했습니다. Tailscale 연결을 확인하세요."
        }
    }

    @MainActor
    private func enableNotifications() async {
        let allowed = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])) == true
        notifications = allowed
        notificationFeedback = allowed ? nil : "iPhone 설정에서 printowl 알림을 허용할 수 있습니다."
    }
}

private func supplyChannel(_ key: String) -> String {
    if key == "external" { return "외부 스풀" }
    let pair = key.split(separator: ".")
    return pair.count == 2 ? "AMS \(pair[0]) · 슬롯 \(pair[1])" : "위치 미지정"
}

private struct DryboxCard: View {
    let sensor: SupplySnapshot.Box?
    let data: SupplySnapshot
    let monitor: PrinterMonitor
    let endpoint: MonitorEndpoint
    let refresh: () -> Void
    @State private var address = ""
    @State private var ceiling = 40
    @State private var problem = false
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let box = sensor {
                Text(box.name).font(.headline)
                Text(box.status).foregroundStyle(box.status == "정상" ? Color.mint : Color.orange)
                if let last = box.history.last {
                    HStack {
                        Text("\(last.temp, specifier: "%.1f") °C").foregroundStyle(.orange)
                        Spacer()
                        Text("\(last.rh, specifier: "%.1f") %").foregroundStyle(.mint)
                    }.font(.title2.bold()).monospacedDigit()
                    Text("수신 \(box.received ?? "—") KST" + (box.expected.map { " · 다음 예상 " + $0 } ?? ""))
                        .font(.caption)
                    if let signal = last.rssi { Text("신호 \(signal) dBm").font(.caption) }
                    ForEach(["온도 °C", "습도 %"], id: \.self) { key in
                        let isRH = key == "습도 %"
                        let values = box.history.map { isRH ? $0.rh : $0.temp }
                        let low = values.min() ?? 0
                        let high = values.max() ?? 0
                        Text("\(key)  \(low, specifier: "%.1f") – \(high, specifier: "%.1f")").font(.caption)
                        Canvas { ctx, size in
                            let start = box.history.first?.received ?? 0
                            let span = Double(max(1, last.received - start))
                            var line = Path()
                            let ink: GraphicsContext.Shading = .color(isRH ? .mint : .orange)
                            for (i, sample) in box.history.enumerated() {
                                let x = 4 + (size.width - 8) * Double(sample.received - start) / span
                                let y = 4 + (size.height - 8) * (high - values[i]) / max(1, high - low)
                                let point = CGPoint(x: x, y: y)
                                if i == 0 || sample.received - box.history[i-1].received >= 4500 {
                                    line.move(to: point)
                                } else { line.addLine(to: point) }
                                ctx.fill(Path(ellipseIn: CGRect(x: x-3, y: y-3, width: 6, height: 6)), with: ink)
                            }
                            ctx.stroke(line, with: ink, lineWidth: 2)
                        }.frame(height: 44)
                    }
                    DisclosureGroup("최근 \(box.history.count)회 측정 기록") {
                        ForEach(box.history, id: \.received) { sample in
                            Text("\(Date(timeIntervalSince1970: Double(sample.received)).formatted())  \(sample.temp, specifier: "%.2f") °C  \(sample.rh, specifier: "%.2f")%").font(.caption)
                        }
                    }
                }
                let labels = data.spools.filter { $0.box == box.id }.map(\.label)
                Text("보관 스풀 · " + (labels.isEmpty ? "미지정" : labels.joined(separator: ", "))).font(.footnote)
            }
            DisclosureGroup(sensor == nil ? "보관함 센서 등록" : "습도 경고 기준 \(sensor?.ceiling ?? 40)%") {
                if let sensor { Text(sensor.address).font(.caption) }
                else {
                    TextField("BLE 주소 AA:BB:CC:DD:EE:FF", text: $address)
                        .textFieldStyle(.roundedBorder).autocorrectionDisabled()
                }
                Stepper("\(ceiling)% 초과 시 경고", value: $ceiling, in: 1...100)
                if problem { Text("주소와 연결 상태를 확인하고 새로고침하세요.").foregroundStyle(.orange) }
                Button("저장") { Task { await save() } }.disabled(busy)
            }
        }
        .padding().background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 14))
        .onAppear { ceiling = sensor?.ceiling ?? 40 }
    }

    @MainActor private func save() async {
        struct Change: Encodable {
            let op = "drybox"
            let address: String
            let ceiling, revision: Int
        }
        busy = true
        defer { busy = false }
        do {
            let mac = sensor?.address ?? address.trimmingCharacters(in: .whitespacesAndNewlines)
            try await monitor.saveSupply(Change(address: mac, ceiling: ceiling, revision: data.revision), endpoint: endpoint)
            refresh()
        } catch { problem = true }
    }
}

private struct SupplyPanel: View {
    let monitor: PrinterMonitor
    let section: PrintowlSection
    let address: String
    let active: Bool
    let refresh: () -> Void
    @State private var data: SupplySnapshot?
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(section == .materials ? "보관함 및 사용량" : "부품별 정비 알림").font(.headline)
                Spacer()
                Button(action: refresh) { Image(systemName: "arrow.clockwise") }
                    .accessibilityLabel("새로고침")
            }
            if let problem {
                Text(problem).font(.footnote).foregroundStyle(.orange)
            } else if let data, let endpoint = MonitorEndpoint(address) {
                if section == .materials {
                    if let boxes = data.boxes {
                        ForEach(boxes) { box in
                            DryboxCard(sensor: box, data: data, monitor: monitor, endpoint: endpoint, refresh: refresh)
                        }
                        if boxes.count < 8 {
                            DryboxCard(sensor: nil, data: data, monitor: monitor, endpoint: endpoint, refresh: refresh)
                        }
                    } else { Text("BLE 보관함은 Windows 서버 0.4.1부터 지원합니다.").font(.footnote) }
                    Text("작업별 사용량").font(.headline)
                    Text("예상량을 저장하면 완료 시 한 번 차감합니다. 완료 후 저장하면 즉시 차감합니다. 공급이 바뀐 작업은 보류합니다.")
                        .font(.footnote).foregroundStyle(.secondary)
                    if data.runs.isEmpty { Text("새 출력이 감지되면 여기에 표시됩니다.").font(.footnote) }
                    ForEach(data.runs) { run in
                        SupplyForm(item: .run(run), data: data, monitor: monitor, endpoint: endpoint, saved: refresh)
                    }
                    Text("공급 위치와 보관 관리").font(.headline)
                    Text("보관함에서 직접 측정한 습도만 입력하세요. 날짜와 측정일은 한국 시간 기준입니다.")
                        .font(.footnote).foregroundStyle(.secondary)
                    if data.spools.isEmpty { Text("먼저 스풀을 등록하세요.").font(.footnote) }
                    ForEach(data.spools) { spool in
                        SupplyForm(item: .spool(spool), data: data, monitor: monitor, endpoint: endpoint, saved: refresh)
                    }
                } else {
                    Text(data.rules.isEmpty ? "정비 이력을 먼저 등록하세요." :
                        "같은 부품과 작업 종류의 최근 정비가 기준입니다. 0을 입력하면 알림이 꺼집니다.")
                        .font(.footnote).foregroundStyle(.secondary)
                    ForEach(data.rules) { rule in
                        SupplyForm(item: .rule(rule), data: data, monitor: monitor, endpoint: endpoint, saved: refresh)
                    }
                }
            } else {
                ProgressView()
            }
        }
        .monitorCard()
        .task(id: active) {
            guard active, let endpoint = MonitorEndpoint(address) else { return }
            do {
                let result = try await monitor.supplies(section, endpoint: endpoint)
                try Task.checkCancellation()
                data = result
                problem = nil
                while section == .materials, result.boxes != nil {
                    try await Task.sleep(for: .seconds(30))
                    let latest = try await monitor.supplies(section, endpoint: endpoint)
                    try Task.checkCancellation()
                    // Keep the editor's revision until an explicit refresh.
                    if latest.revision == result.revision { data?.boxes = latest.boxes }
                }
            } catch MonitorError.httpStatus(404) {
                problem = "이 기능은 집 서버 printowl 0.3.0부터 사용할 수 있습니다."
            } catch {
                if !Task.isCancelled { problem = "불러오지 못했습니다. 연결 후 새로고침하세요." }
            }
        }
    }
}

private struct SupplyForm: View {
    enum Item {
        case run(SupplySnapshot.Run)
        case spool(SupplySnapshot.Spool)
        case rule(SupplySnapshot.Rule)
    }
    let item: Item
    let data: SupplySnapshot
    let monitor: PrinterMonitor
    let endpoint: MonitorEndpoint
    let saved: () -> Void
    @State private var spool = 0
    @State private var amount = ""
    @State private var basis = "슬라이서 예상"
    @State private var sensorID = 0
    @State private var channel = ""
    @State private var opened = ""
    @State private var dried = ""
    @State private var storage = ""
    @State private var humidity = ""
    @State private var correction = ""
    @State private var unit = "hours"
    @State private var interval = ""
    @State private var busy = false
    @State private var errorMessage: String?

    var body: some View {
        Divider()
        DisclosureGroup {
            VStack(alignment: .leading, spacing: 12) {
                switch item {
                case .run(let run):
                    Text([supplyChannel(run.channel), run.assignment, data.spools.first { $0.id == run.spool }?.label]
                        .compactMap { $0 }.joined(separator: " · ")).font(.footnote)
                    if run.editable && !data.spools.isEmpty {
                        Picker("사용한 스풀", selection: $spool) {
                            Text("선택").tag(0)
                            ForEach(data.spools) { Text($0.label).tag($0.id) }
                        }
                        field("사용량 (g) · 비우면 연결만", $amount, .decimalPad)
                        if run.state == "COMPLETED" {
                            Picker("사용량 출처", selection: $basis) {
                                Text("슬라이서 예상").tag("슬라이서 예상")
                                Text("저울 실측").tag("저울 실측")
                            }
                        } else {
                            Text("슬라이서 예상량을 입력하세요.").font(.footnote)
                        }
                        saveButton(run.state == "COMPLETED" && !amount.isEmpty ? "저장하고 차감" : "작업에 저장")
                            .disabled(spool == 0)
                    }
                case .spool(let s):
                    spoolFields(s)
                    saveButton("스풀 정보 저장")
                case .rule(let r):
                    Text("최근 정비 · \(r.basis)").font(.footnote)
                    Picker("기준", selection: $unit) {
                        Text("가동시간").tag("hours")
                        Text("정비일").tag("days")
                    }.pickerStyle(.segmented)
                    field(unit == "hours" ? "알림 간격 (시간)" : "알림 간격 (일)", $interval, .numberPad)
                    saveButton("주기 저장")
                }
                if let errorMessage { Text(errorMessage).foregroundStyle(.orange).font(.footnote) }
            }
            .padding(.top, 8).disabled(busy)
        } label: {
            VStack(alignment: .leading, spacing: 5) {
                switch item {
                case .run(let r):
                    Text(r.label)
                    Text((["PRINTING": "출력 중", "PAUSED": "일시정지", "COMPLETED": "완료",
                           "FAILED": "실패"][r.state] ?? "종료 미확인") + " · " + r.receipt).font(.footnote).foregroundStyle(.secondary)
                case .spool(let s):
                    Text(s.label)
                    Text(supplyChannel(s.channel) + " · " + (s.remaining.map { "\($0.formatted()) g" } ?? "잔량 미입력"))
                    Text((s.age.map { "개봉 \($0)일 · " } ?? "개봉일 미입력 · ") + s.verdict)
                        .font(.footnote).foregroundStyle(.secondary)
                case .rule(let r):
                    Text("\(r.part) · \(r.kind)")
                    Text(r.status).font(.footnote).foregroundStyle(r.due ? Color.orange : Color.secondary)
                }
            }.font(.subheadline).fixedSize(horizontal: false, vertical: true)
        }
        .onAppear {
            switch item {
            case .run(let r):
                spool = r.spool ?? 0
                amount = r.grams.map { String($0) } ?? ""
                basis = r.basis ?? "슬라이서 예상"
            case .spool(let s):
                channel = s.channel
                sensorID = s.box ?? 0
                opened = s.opened
                dried = s.dried
                storage = s.storage
            case .rule(let r):
                interval = String(r.every)
                unit = r.unit
            }
        }
    }

    @ViewBuilder private func spoolFields(_ s: SupplySnapshot.Spool) -> some View {
        if let guide = s.guide { Text(guide).font(.footnote) }
        if let days = s.dryAge { Text("건조 후 \(days)일 경과").font(.footnote) }
        if let value = s.rh, let day = s.sampled { Text("보관함 \(value.formatted())% · \(day)").font(.footnote) }
        Picker("공급 위치", selection: $channel) {
            Text("위치 미지정").tag("")
            Text("외부 스풀").tag("external")
            ForEach(0..<16, id: \.self) { slot in
                let key = "\(slot / 4 + 1).\(slot % 4 + 1)"
                Text(supplyChannel(key)).tag(key)
            }
        }
        field("개봉일 (YYYY-MM-DD)", $opened, .numbersAndPunctuation)
        field("마지막 건조일 (YYYY-MM-DD)", $dried, .numbersAndPunctuation)
        if let boxes = data.boxes, !boxes.isEmpty {
            Picker("보관함 센서", selection: $sensorID) {
                Text("미지정").tag(0)
                ForEach(boxes) { Text($0.name).tag($0.id) }
            }
        }
        field("보관 방식", $storage, .default)
        field("오늘 측정한 보관함 습도 (%)", $humidity, .decimalPad)
        field("잔량 보정 (g) · 선택", $correction, .decimalPad)
    }

    private func field(_ label: String, _ value: Binding<String>, _ keyboard: UIKeyboardType) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            TextField(label, text: value).keyboardType(keyboard).textFieldStyle(.roundedBorder)
        }
    }

    private func saveButton(_ title: String) -> some View {
        Button(busy ? "저장 중…" : title) {
            Task { await submit() }
        }.buttonStyle(.borderedProminent)
    }

    private enum InputError: Error { case invalid }
    private func number(_ value: String) throws -> Double? {
        if value.isEmpty { return nil }
        guard let amount = Double(value.replacingOccurrences(of: ",", with: ".")), amount.isFinite,
              amount >= 0 else { throw InputError.invalid }
        return amount
    }

    @MainActor private func submit() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do {
            switch item {
            case .run(let r):
                struct Use: Encodable {
                    let op = "usage"
                    let id, revision, spool: Int
                    let grams: Double?
                    let basis: String?
                }
                let grams = try number(amount)
                try await monitor.saveSupply(Use(id: r.id, revision: r.revision, spool: spool,
                                                 grams: grams, basis: grams == nil ? nil : basis), endpoint: endpoint)
            case .spool(let s):
                struct Slot: Encodable {
                    let op = "slot"
                    let id, revision: Int
                    let box: Int?
                    let channel, opened, dried, storage: String
                    let rh, remaining: Double?
                }
                try await monitor.saveSupply(Slot(id: s.id, revision: data.revision, box: data.boxes == nil ? nil : sensorID, channel: channel, opened: opened,
                    dried: dried, storage: storage, rh: number(humidity), remaining: number(correction)), endpoint: endpoint)
            case .rule(let r):
                struct Service: Encodable {
                    let op = "service"
                    let record, version, revision, every: Int
                    let unit: String
                }
                guard let every = Int(interval) else { throw InputError.invalid }
                try await monitor.saveSupply(Service(record: r.record, version: r.version, revision: r.revision,
                                                     every: every, unit: unit), endpoint: endpoint)
            }
            saved()
        } catch MonitorError.httpStatus(409) {
            errorMessage = "다른 기기에서 변경했거나 이미 사용 중인 위치입니다. 새로고침해 주세요."
        } catch {
            errorMessage = "저장 실패 · 연결 상태와 날짜, 사용량, 주기를 확인해 주세요."
        }
    }
}
