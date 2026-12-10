import SwiftUI
import UIKit
import UserNotifications

@main
struct PrintowlApp: App {
    @UIApplicationDelegateAdaptor(NotificationDelegate.self) private var notificationDelegate

    var body: some Scene {
        WindowGroup {
            MonitorScreen()
                .preferredColorScheme(.dark)
        }
    }
}

final class NotificationDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }
}

private struct MonitorScreen: View {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var monitor = PrinterMonitor()
    @AppStorage("ServerAddress") private var address = ""
    @AppStorage("ForegroundNotifications") private var notifications = false
    @AppStorage("LastNotifiedIncident") private var lastNotifiedIncident = ""
    @AppStorage("SelectedSection") private var section = PrintowlSection.print

    private static let accent = Color(red: 0.60, green: 0.33, blue: 1)
    private static let secondaryText = Color.white.opacity(0.66)
    private static let warning = Color(red: 1, green: 0.72, blue: 0.42)

    private struct Polling: Equatable {
        let address: String
        let active: Bool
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
        .onChange(of: monitor.visionAlert?.id) {
            guard notifications, scenePhase == .active, let alert = monitor.visionAlert else { return }
            let incident = "\(address)|\(alert.id)"
            guard lastNotifiedIncident != incident else { return }
            lastNotifiedIncident = incident
            Task {
                let content = UNMutableNotificationContent()
                content.title = alert.title
                content.body = alert.detail
                content.sound = .default
                try? await UNUserNotificationCenter.current().add(
                    UNNotificationRequest(identifier: alert.id, content: content, trigger: nil)
                )
            }
        }
    }

    @ViewBuilder
    private var sectionContent: some View {
        switch section {
        case .print:
            if monitor.connection == .unconfigured {
                setupCard
            } else {
                progressCard
                cameraCard
                visionCard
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
            ConnectionSettings(address: $address, notifications: $notifications)
        default:
            if MonitorEndpoint(address) == nil {
                setupCard
            } else {
                SectionPanel(section: section, address: address, active: scenePhase == .active, monitor: monitor)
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
                Text("Bambu Lab P1S")
                    .font(.subheadline)
                    .foregroundStyle(Self.secondaryText)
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
            Text("Mac의 printowl Tailscale HTTPS 주소를 입력하세요.")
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
        }
        .monitorCard()
    }

    private func alertCard(_ alert: VisionAlert) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 5) {
                Text(alert.title)
                    .font(.headline)
                    .foregroundStyle(Self.warning)
                Text(alert.detail)
                    .font(.subheadline)
            }
        } icon: {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(Self.warning)
        }
        .monitorCard(fill: Self.warning.opacity(0.09))
        .accessibilityElement(children: .combine)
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

private struct SectionPanel: View {
    let section: PrintowlSection
    let address: String
    let active: Bool
    let monitor: PrinterMonitor

    @State private var cards: [ReadOnlySection.Card]?
    @State private var receivedAt: Date?
    @State private var problem: String?

    private struct Reading: Equatable {
        let address: String
        let section: PrintowlSection
        let active: Bool
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(section.title)
                .font(.title2.weight(.bold))
                .accessibilityAddTraits(.isHeader)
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
            ForEach(Array((cards ?? []).enumerated()), id: \.offset) { _, card in
                cardView(card)
            }
        }
        .task(id: Reading(address: address, section: section, active: active)) {
            await read()
        }
    }

    private func cardView(_ card: ReadOnlySection.Card) -> some View {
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
                .font(.subheadline)
                .accessibilityElement(children: .combine)
            }
            ForEach(Array(card.notes.enumerated()), id: \.offset) { _, note in
                Text(note)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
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
                let result = try await monitor.readSection(section, endpoint: endpoint)
                guard !Task.isCancelled else { return }
                cards = result.cards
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
                return "Tailscale 로그인 및 Mac의 조회 권한을 확인하세요."
            case .httpStatus(404):
                return "Mac의 printowl에서 이 조회 화면을 열 수 없습니다."
            case .invalidResponse:
                return "Mac의 printowl에서 받은 화면 데이터를 확인할 수 없습니다."
            default:
                break
            }
        }
        return cards == nil ? "Mac의 printowl 연결을 확인하세요." : "갱신에 실패해 마지막 조회를 표시합니다."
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
    @Binding var address: String
    @Binding var notifications: Bool
    @State private var draft = ""
    @State private var notificationFeedback: String?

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
                Text(notificationFeedback ?? "앱 화면을 열어 둔 동안 감지한 새 경고를 표시합니다.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .monitorCard()
        }
        .onAppear { draft = address }
    }

    @MainActor
    private func enableNotifications() async {
        let allowed = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])) == true
        notifications = allowed
        notificationFeedback = allowed ? nil : "iPhone 설정에서 printowl 알림을 허용할 수 있습니다."
    }
}
