import CryptoKit
import Foundation
import SwiftUI
import UIKit

enum PrintowlSection: String, CaseIterable, Identifiable {
    case print
    case dashboard
    case preflight
    case jobs
    case materials
    case maintenance
    case settings

    var id: String { rawValue }

    var title: String {
        switch self {
        case .print: return "출력"
        case .dashboard: return "대시보드"
        case .preflight: return "출력 전 점검"
        case .jobs: return "작업 기록"
        case .materials: return "필라멘트"
        case .maintenance: return "정비"
        case .settings: return "설정"
        }
    }

    var symbol: String {
        switch self {
        case .print: return "printer"
        case .dashboard: return "square.grid.2x2"
        case .preflight: return "checkmark.circle"
        case .jobs: return "clock"
        case .materials: return "circle.circle"
        case .maintenance: return "wrench.and.screwdriver"
        case .settings: return "gearshape"
        }
    }
}

struct ReadOnlySection: Decodable {
    let version: Int
    let section: String
    let cards: [Card]
    let months: [String]?
    let selectedMonth: String?
    let page: Int?
    let pageCount: Int?

    enum CodingKeys: String, CodingKey {
        case version, section, cards, months, page
        case selectedMonth = "selected_month"
        case pageCount = "page_count"
    }

    struct Card: Decodable {
        let title: String
        let status: String?
        let tone: String?
        let rows: [Row]
        let notes: [String]
    }

    struct Row: Decodable {
        let label: String
        let value: String
    }
}

struct MonitorResponse: Decodable {
    let version: Int
    let print: PrinterSnapshot
    let vision: VisionSnapshot
}

struct PrinterSnapshot: Decodable {
    let jobName: String?
    let jobState: String?
    let statusFresh: Bool
    let statusReceivedAt: String?
    let progressPct: Double?
    let layer: Double?
    let totalLayers: Double?
    let remainingMin: Double?
    let nozzleC: Double?
    let nozzleTargetC: Double?
    let bedC: Double?
    let bedTargetC: Double?
    let camera: CameraSnapshot
    let filament: ActiveFilament?
    let printSettings: ActivePrintSettings?

    var jobLabel: String {
        switch jobState {
        case "PRINTING": return "출력 중"
        case "PAUSED": return "일시정지"
        case "COMPLETED": return "출력 완료"
        case "IDLE": return "대기 중"
        case "FAILED": return "출력 실패"
        case "CANCELED", "CANCELLED": return "출력 취소"
        default: return "출력 상태 확인 중"
        }
    }
}

struct ActiveFilament: Decodable {
    let source: String
    let amsUnit: Int?
    let amsSlot: Int?
    let material: String?
    let colorHex: String?

    var supply: String {
        switch source {
        case "external": return "외부 스풀"
        case "none": return "로드된 공급원 없음"
        case "ams":
            if let amsUnit, let amsSlot { return "AMS \(amsUnit) · 슬롯 \(amsSlot)" }
            return "AMS · 슬롯 확인 필요"
        default: return "미수신"
        }
    }
}

struct ActivePrintSettings: Decodable {
    let nozzleTargetC: Double?
    let bedTargetC: Double?
    let speedPct: Double?
    let speedMode: Int?

    var speedLabel: String? {
        if let speedPct { return "\(speedPct.formatted())%" }
        switch speedMode {
        case 1: return "저소음"
        case 2: return "표준"
        case 3: return "스포츠"
        case 4: return "최고속"
        default: return nil
        }
    }
}

struct CameraSnapshot: Decodable {
    let fresh: Bool
    let state: String?
    let statusLabel: String?
    let receivedAt: String?
    let frameId: String?

    var currentFrame: String? {
        guard fresh, state == "receiving", let frameId, let receivedAt, !receivedAt.isEmpty,
              frameId.utf8.count == 64,
              frameId.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else {
            return nil
        }
        return frameId
    }
}

struct VisionSnapshot: Decodable {
    let state: String?
    let alert: VisionAlert?

    var stateLabel: String {
        switch state {
        case "monitoring": return "자동 감시 중"
        case "analyzing": return "카메라 프레임 판독 중"
        case "unavailable": return "자동 감시 상태 확인 필요"
        case "disabled": return "자동 감시 꺼짐"
        default: return "자동 감시 대기 중"
        }
    }
}

struct VisionAlert: Decodable {
    let id: String
    let title: String
    let detail: String
    let receivedAt: String?
    let reviewedNormal: Bool?
    let reminderNumber: Int?
}

struct SpoolFormFields: Encodable, Equatable {
    var maker = ""
    var product = ""
    var material = ""
    var color = ""
    var openedOn: String?
    var lastDriedOn: String?
    var storage = ""
    var remainingG: Double?
    var remainingSource: String?
    var note = ""
}

/// Features this app build expects from `GET /api/v1/version`.
enum ServerCapability: String, CaseIterable, Identifiable {
    case jobMonths = "job_months"
    case spoolRegistration = "spool_registration"
    case partMaintenance = "part_maintenance"
    case activeFilament = "active_filament"
    case visionReview = "vision_review"
    case nativePush = "native_push"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .jobMonths: return "월별 작업 기록"
        case .spoolRegistration: return "iPhone 스풀 등록"
        case .partMaintenance: return "부품별 정비 기록"
        case .activeFilament: return "공급 슬롯·출력 설정"
        case .visionReview: return "경고 정상 확인"
        case .nativePush: return "잠금 화면 알림"
        }
    }
}

struct ServerVersion: Equatable {
    let version: String
    let capabilities: Set<String>

    var missing: [ServerCapability] {
        ServerCapability.allCases.filter { !capabilities.contains($0.rawValue) }
    }

    init?(data: Data) {
        struct Payload: Decodable {
            let version: String
            let capabilities: [String]
        }
        guard let payload = try? JSONDecoder().decode(Payload.self, from: data),
              (1...32).contains(payload.version.utf8.count),
              payload.version.utf8.allSatisfy({ byte in
                  (48...57).contains(byte) || (65...90).contains(byte) || (97...122).contains(byte)
                      || byte == 43 || byte == 45 || byte == 46
              }),
              payload.capabilities.count <= 64,
              payload.capabilities.allSatisfy({ name in
                  (1...64).contains(name.utf8.count)
                      && name.utf8.allSatisfy { byte in
                          (97...122).contains(byte) || (48...57).contains(byte) || byte == 95
                      }
              }) else { return nil }
        version = payload.version
        capabilities = Set(payload.capabilities)
    }
}

/// Result of the server version probe. Only `.outdated` (HTTP 404 on the version route) means
/// the server predates this app; access and network failures never imply an old server.
enum ServerCompatibility: Equatable {
    case unconfigured
    case checking
    case supported(ServerVersion)
    case outdated
    case denied
    case unavailable
    case invalidResponse
}

enum AppBuild {
    static var label: String {
        let info = Bundle.main.infoDictionary
        let version = (info?["CFBundleShortVersionString"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        let build = (info?["CFBundleVersion"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        switch (version, build) {
        case let (version?, build?): return "\(version) (빌드 \(build))"
        case let (version?, nil): return "\(version) (빌드 확인 불가)"
        case let (nil, build?): return "버전 확인 불가 (빌드 \(build))"
        case (nil, nil): return "버전 확인 불가"
        }
    }
}

struct MonitorEndpoint {
    private let base: URLComponents

    init?(_ value: String) {
        let address = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard var components = URLComponents(string: address),
              let host = components.host?.lowercased(),
              let scheme = components.scheme?.lowercased(),
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              components.percentEncodedPath.isEmpty || components.percentEncodedPath == "/",
              components.port.map({ (1...65_535).contains($0) }) != false,
              components.url != nil else { return nil }
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        let privateHTTPS = scheme == "https" && host.hasSuffix(".ts.net") && labels.count == 4
            && components.port.map({ $0 == 443 || $0 == 8443 }) != false
            && labels.allSatisfy { label in
                (1...63).contains(label.utf8.count) && label.first != "-" && label.last != "-"
                    && label.utf8.allSatisfy {
                        (97...122).contains($0) || (48...57).contains($0) || $0 == 45
                    }
            }
#if DEBUG && targetEnvironment(simulator)
        let simulatorLoopback = scheme == "http" && (host == "127.0.0.1" || host == "localhost")
#else
        let simulatorLoopback = false
#endif
        guard privateHTTPS || simulatorLoopback else { return nil }
        components.scheme = scheme
        components.host = host
        if scheme == "https", components.port == 443 { components.port = nil }
        components.path = ""
        base = components
    }

    var address: String { base.string ?? "" }

    var host: String { base.host ?? "" }

    func versionURL() throws -> URL {
        try url(path: "/api/v1/version")
    }

    func statusURL() throws -> URL {
        try url(path: "/api/v1/print")
    }

    func frameURL(_ frameID: String) throws -> URL {
        try url(path: "/api/v1/frame.jpg", query: [URLQueryItem(name: "frame", value: frameID)])
    }

    func sectionURL(_ section: PrintowlSection, month: String? = nil, page: Int = 1) throws -> URL {
        guard section != .print, section != .settings else { throw MonitorError.invalidResponse }
        var query: [URLQueryItem] = []
        if section == .jobs {
            if let month { query.append(URLQueryItem(name: "month", value: month)) }
            if page > 1 { query.append(URLQueryItem(name: "page", value: String(page))) }
        }
        return try url(path: "/api/v1/views/\(section.rawValue)", query: query.isEmpty ? nil : query)
    }

    func spoolURL() throws -> URL { try url(path: "/api/v1/spools") }

    func reviewURL() throws -> URL { try url(path: "/api/v1/vision/normal") }

    func nativePushURL(_ action: NativePushAction) throws -> URL {
        try url(path: "/api/v1/apns/\(action.rawValue)")
    }

    private func url(path: String, query: [URLQueryItem]? = nil) throws -> URL {
        var components = base
        components.path = path
        components.queryItems = query
        guard let url = components.url else { throw MonitorError.invalidResponse }
        return url
    }
}

enum NativePushAction: String, Equatable {
    case status, register, unregister, test
}

enum MonitorError: Error {
    case invalidResponse
    case httpStatus(Int)
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

@MainActor
final class PrinterMonitor: ObservableObject {
    @Published private(set) var response: MonitorResponse?
    @Published private var displayedFrame: DisplayedFrame?
    @Published private(set) var frameLoadingFailed = false
    @Published private(set) var connection = Connection.unconfigured
    @Published private(set) var compatibility = ServerCompatibility.unconfigured
    @Published private(set) var compatibilityCheckedAt: Date?
    @Published private(set) var checkingCompatibility = false
    @Published private(set) var compatibilityRequest = 0

    private var compatibilityAddress: String?
    private var compatibilityID = UUID()

    private struct DisplayedFrame {
        let id: String
        let image: UIImage
        let receivedAt: String?
    }

    var image: UIImage? { displayedFrame?.image }
    var frameReceivedAt: String? { displayedFrame?.receivedAt }

    enum Connection: Equatable {
        case unconfigured, connecting, connected, unavailable

        var label: String {
            switch self {
            case .unconfigured: return "접속 주소 필요"
            case .connecting: return "연결 중"
            case .connected: return "원격 연결됨"
            case .unavailable: return "연결 끊김"
            }
        }
    }

    private static func makeSession(requestTimeout: TimeInterval, resourceTimeout: TimeInterval) -> URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForRequest = requestTimeout
        configuration.timeoutIntervalForResource = resourceTimeout
        return URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
    }

    private let session = makeSession(requestTimeout: 5, resourceTimeout: 6)
    private let pushTestSession = makeSession(requestTimeout: 23, resourceTimeout: 25)
    private var frameTask: Task<Void, Never>?
    private var frameExpiryTask: Task<Void, Never>?
    private var requestedFrame: String?
    private var monitorID = UUID()

    var statusIsCurrent: Bool {
        connection == .connected && response?.print.statusFresh == true
    }

    var visionAlert: VisionAlert? {
        guard connection == .connected else { return nil }
        return response?.vision.alert
    }

    func requestCompatibilityCheck() {
        guard !checkingCompatibility else { return }
        compatibilityRequest &+= 1
    }

    /// Reads the server version while the app is active. Keeps the last result for the same
    /// address while backgrounded and clears it when the address changes.
    func checkCompatibility(address: String, active: Bool) async {
        let id = UUID()
        compatibilityID = id
        checkingCompatibility = false
        guard let endpoint = MonitorEndpoint(address) else {
            compatibilityAddress = nil
            compatibility = .unconfigured
            compatibilityCheckedAt = nil
            return
        }
        if compatibilityAddress != endpoint.address {
            compatibilityAddress = endpoint.address
            compatibility = .checking
            compatibilityCheckedAt = nil
        }
        guard active else { return }
        defer {
            if compatibilityID == id { checkingCompatibility = false }
        }
        while !Task.isCancelled {
            checkingCompatibility = true
            let result = await probeVersion(endpoint)
            guard !Task.isCancelled, compatibilityID == id else { return }
            compatibility = result
            compatibilityCheckedAt = .now
            checkingCompatibility = false
            switch result {
            case .supported, .outdated:
                try? await Task.sleep(for: .seconds(300))
            default:
                try? await Task.sleep(for: .seconds(20))
            }
        }
    }

    private func probeVersion(_ endpoint: MonitorEndpoint) async -> ServerCompatibility {
        do {
            let data = try await fetch(endpoint.versionURL(), mimeType: "application/json", sizeLimit: 4096)
            guard let version = ServerVersion(data: data) else { return .invalidResponse }
            return .supported(version)
        } catch MonitorError.httpStatus(404) {
            do {
                let data = try await fetch(endpoint.statusURL(), mimeType: "application/json", sizeLimit: 64 * 1024)
                let decoder = JSONDecoder()
                decoder.keyDecodingStrategy = .convertFromSnakeCase
                return try decoder.decode(MonitorResponse.self, from: data).version == 1 ? .outdated : .invalidResponse
            } catch MonitorError.httpStatus(401), MonitorError.httpStatus(403) {
                return .denied
            } catch {
                return .invalidResponse
            }
        } catch MonitorError.httpStatus(401), MonitorError.httpStatus(403) {
            return .denied
        } catch MonitorError.invalidResponse {
            return .invalidResponse
        } catch {
            return .unavailable
        }
    }

    func readSection(_ section: PrintowlSection, endpoint: MonitorEndpoint, month: String? = nil,
                     page: Int = 1) async throws -> ReadOnlySection {
        let data = try await fetch(
            endpoint.sectionURL(section, month: month, page: page), mimeType: "application/json", sizeLimit: 256 * 1024
        )
        let result = try JSONDecoder().decode(ReadOnlySection.self, from: data)
        guard result.version == 1, result.section == section.rawValue else { throw MonitorError.invalidResponse }
        return result
    }

    func registerSpool(_ fields: SpoolFormFields, requestID: UUID, endpoint: MonitorEndpoint) async throws {
        struct Submission: Encodable { let requestId: String; let fields: SpoolFormFields }
        struct Receipt: Decodable { let spool_id: Int }
        let data = try await post(
            Submission(requestId: requestID.uuidString.lowercased(), fields: fields),
            url: endpoint.spoolURL(), origin: endpoint.address
        )
        guard try JSONDecoder().decode(Receipt.self, from: data).spool_id > 0 else {
            throw MonitorError.invalidResponse
        }
    }

    func markNormal(_ incidentID: String, endpoint: MonitorEndpoint) async throws {
        struct Review: Encodable { let incidentId: String }
        struct Receipt: Decodable { let accepted: Bool }
        let data = try await post(Review(incidentId: incidentID), url: endpoint.reviewURL(), origin: endpoint.address)
        guard try JSONDecoder().decode(Receipt.self, from: data).accepted else { throw MonitorError.invalidResponse }
    }

    func nativePushIsConfigured(at endpoint: MonitorEndpoint) async throws -> Bool {
        struct Status: Decodable { let configured: Bool }
        do {
            let data = try await fetch(endpoint.nativePushURL(.status), mimeType: "application/json", sizeLimit: 2048)
            return try JSONDecoder().decode(Status.self, from: data).configured
        } catch MonitorError.httpStatus(404) {
            return false
        }
    }

    func changeNativePush(_ action: NativePushAction, registrationID: UUID, endpoint: MonitorEndpoint,
                          token: Data? = nil) async throws {
        struct NativePushRequest: Encodable { let registrationId: String; let deviceToken: String? }
        struct Receipt: Decodable { let accepted: Bool }
        let deviceToken = token?.map { String(format: "%02x", $0) }.joined()
        let data = try await post(
            NativePushRequest(registrationId: registrationID.uuidString.lowercased(), deviceToken: deviceToken),
            url: endpoint.nativePushURL(action), origin: endpoint.address,
            using: action == .test ? pushTestSession : nil
        )
        guard try JSONDecoder().decode(Receipt.self, from: data).accepted else { throw MonitorError.invalidResponse }
    }

    private func post<T: Encodable>(_ body: T, url: URL, origin: String, using alternative: URLSession? = nil) async throws -> Data {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue(origin, forHTTPHeaderField: "Origin")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.httpBody = try encoder.encode(body)
        let (data, result) = try await (alternative ?? session).data(for: request)
        guard let http = result as? HTTPURLResponse else { throw MonitorError.invalidResponse }
        guard http.statusCode == 200 else { throw MonitorError.httpStatus(http.statusCode) }
        guard http.mimeType == "application/json", data.count <= 2048 else { throw MonitorError.invalidResponse }
        return data
    }

    func run(address: String, active: Bool) async {
        let id = UUID()
        monitorID = id
        clearCamera()
        response = nil
        guard active, let endpoint = MonitorEndpoint(address) else {
            connection = .unconfigured
            return
        }
        connection = .connecting
        defer {
            if monitorID == id {
                clearCamera()
                response = nil
                connection = .unconfigured
            }
        }
        while !Task.isCancelled {
            do {
                let data = try await fetch(
                    endpoint.statusURL(), mimeType: "application/json", sizeLimit: 64 * 1024
                )
                guard !Task.isCancelled, monitorID == id else { return }
                let decoder = JSONDecoder()
                decoder.keyDecodingStrategy = .convertFromSnakeCase
                let snapshot = try decoder.decode(MonitorResponse.self, from: data)
                guard snapshot.version == 1 else { throw MonitorError.invalidResponse }
                response = snapshot
                connection = .connected
                updateCamera(snapshot.print.camera, endpoint: endpoint, monitorID: id)
            } catch {
                guard !Task.isCancelled, monitorID == id else { return }
                connection = .unavailable
                clearCamera()
            }
            try? await Task.sleep(for: .seconds(3))
        }
    }

    private func updateCamera(_ camera: CameraSnapshot, endpoint: MonitorEndpoint, monitorID id: UUID) {
        guard let frame = camera.currentFrame else {
            clearCamera()
            return
        }
        guard displayedFrame?.id != frame, frameTask == nil else { return }
        requestedFrame = frame
        frameTask = Task { [weak self] in
            guard let self else { return }
            defer {
                if !Task.isCancelled, monitorID == id, requestedFrame == frame {
                    requestedFrame = nil
                    frameTask = nil
                }
            }
            do {
                let data = try await fetch(
                    endpoint.frameURL(frame), mimeType: "image/jpeg", sizeLimit: 2 * 1024 * 1024
                )
                guard !Task.isCancelled, monitorID == id, requestedFrame == frame else { return }
                let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
                guard digest == frame, let jpeg = UIImage(data: data) else { throw MonitorError.invalidResponse }
                displayedFrame = DisplayedFrame(id: frame, image: jpeg, receivedAt: camera.receivedAt)
                frameLoadingFailed = false
                frameExpiryTask?.cancel()
                frameExpiryTask = Task { [weak self] in
                    try? await Task.sleep(for: .seconds(12))
                    guard !Task.isCancelled, self?.monitorID == id, self?.displayedFrame?.id == frame else { return }
                    self?.displayedFrame = nil
                }
            } catch {
                guard !Task.isCancelled, monitorID == id, requestedFrame == frame else { return }
                frameLoadingFailed = true
            }
        }
    }

    private func clearCamera() {
        frameTask?.cancel()
        frameTask = nil
        frameExpiryTask?.cancel()
        frameExpiryTask = nil
        requestedFrame = nil
        displayedFrame = nil
        frameLoadingFailed = false
    }

    private func fetch(_ url: URL, mimeType: String, sizeLimit: Int) async throws -> Data {
        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.setValue(mimeType, forHTTPHeaderField: "Accept")
        request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
        let (data, result) = try await session.data(for: request)
        guard let http = result as? HTTPURLResponse else { throw MonitorError.invalidResponse }
        guard http.statusCode == 200 else { throw MonitorError.httpStatus(http.statusCode) }
        guard http.mimeType == mimeType, data.count <= sizeLimit else { throw MonitorError.invalidResponse }
        return data
    }
}
