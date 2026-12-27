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
    let baseline: MaintenanceHourBaseline?
    let usageHours: MaintenanceUsageHours?
    let maintenanceRecords: [MaintenanceRecord]?

    enum CodingKeys: String, CodingKey {
        case version, section, cards, months, page, baseline
        case selectedMonth = "selected_month"
        case pageCount = "page_count"
        case usageHours = "usage_hours"
        case maintenanceRecords = "maintenance_records"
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
        let recordID: Int?

        enum CodingKeys: String, CodingKey {
            case label, value
            case recordID = "record_id"
        }
    }
}

struct MaintenanceHourBaseline: Decodable {
    let id: Int
    let hours: Double
    let asOf: String
    let source: String

    enum CodingKeys: String, CodingKey {
        case id, hours, source
        case asOf = "as_of"
    }
}

struct MaintenanceUsageHours: Decodable {
    let totalHours: Double

    enum CodingKeys: String, CodingKey { case totalHours = "total_hours" }
}

struct MaintenanceRecord: Decodable, Identifiable {
    let id: Int
    let revision: Int
    let fields: MaintenanceRecordFields

    enum CodingKeys: CodingKey { case id, revision }

    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: CodingKeys.self)
        id = try data.decode(Int.self, forKey: .id)
        revision = try data.decode(Int.self, forKey: .revision)
        fields = try MaintenanceRecordFields(from: decoder)
    }
}

struct MaintenanceRecordFields: Decodable, Equatable {
    var part = ""
    var kind = "점검"
    var performedOn: String?
    var performedTime: String?
    var hoursAt: Double?
    var hoursSource: String?
    var note: String?

    enum CodingKeys: String, CodingKey {
        case part, kind, note
        case performedOn = "performed_on"
        case performedTime = "performed_time"
        case hoursAt = "hours_at"
        case hoursSource = "hours_source"
    }
}

private struct MaintenanceRecordChanges: Encodable {
    let fields: MaintenanceRecordFields
    let previous: MaintenanceRecordFields?

    func encode(to encoder: Encoder) throws {
        typealias Key = MaintenanceRecordFields.CodingKeys
        var values = encoder.container(keyedBy: Key.self)
        func encode<T: Encodable & Equatable>(_ field: KeyPath<MaintenanceRecordFields, T>, as key: Key) throws {
            let value = fields[keyPath: field]
            if previous.map({ $0[keyPath: field] }) != .some(value) {
                try values.encode(value, forKey: key)
            }
        }
        try encode(\.part, as: .part)
        try encode(\.kind, as: .kind)
        try encode(\.performedOn, as: .performedOn)
        try encode(\.performedTime, as: .performedTime)
        try encode(\.hoursAt, as: .hoursAt)
        try encode(\.hoursSource, as: .hoursSource)
        try encode(\.note, as: .note)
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
    let recording: String?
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
    let sentReminders: Int?
    let pauseBlockers: [String]?
    let remainingSeconds: Int?
    let example: String?
    let notice: String?
    let pauseOutcome: String?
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
    case maintenanceHours = "maintenance_hours"
    case maintenanceEdit = "maintenance_edit"
    case activeFilament = "active_filament"
    case visionReview = "vision_review"
    case nativePush = "native_push"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .jobMonths: return "월별 작업 기록"
        case .spoolRegistration: return "iPhone 스풀 등록"
        case .partMaintenance: return "부품별 정비 기록"
        case .maintenanceHours: return "장비 사용시간 수정"
        case .maintenanceEdit: return "정비 내역 등록·수정"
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

extension MonitorEndpoint {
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

    func maintenanceHoursURL() throws -> URL { try url(path: "/api/v1/maintenance/hours") }

    func maintenanceRecordsURL(editing: Bool) throws -> URL {
        try url(path: editing ? "/api/v1/maintenance/records/edit" : "/api/v1/maintenance/records")
    }

    func reviewURL() throws -> URL { try url(path: "/api/v1/vision/normal") }

    func nativePushURL(_ action: NativePushAction) throws -> URL {
        try url(path: "/api/v1/apns/\(action.rawValue)")
    }

}

enum NativePushAction: String, Equatable {
    case status, register, unregister, test
}

struct PrinterChoice: Decodable, Identifiable {
    let id: String
    let name: String
    let state: String
    let progress_pct: Double?
    let alert: Bool

    static func valid(_ id: String) -> Bool {
        id == "main" || (id.hasPrefix("p1s-") && id.utf8.count == 20 &&
            id.utf8.dropFirst(4).allSatisfy { (48...57).contains($0) || (97...102).contains($0) })
    }

    var title: String {
        let states = ["PRINTING": "출력 중", "IDLE": "대기", "PAUSED": "일시정지",
                      "COMPLETED": "완료", "FAILED": "실패", "CANCELED": "취소"]
        let progress = progress_pct.flatMap { (0...100).contains($0) ? " \(Int($0))%" : nil } ?? ""
        return (alert ? "경고 · " : "") + name + " · " + (states[state] ?? "수신 대기") + progress
    }
}

@MainActor
final class PrinterMonitor: ObservableObject {
    private let printerID: String

    init(printerID: String = "main") {
        self.printerID = printerID
    }

    private func scoped(_ url: URL) throws -> URL {
        if printerID == "main" || url.path.hasPrefix("/api/v1/apns/") ||
            ["/api/v1/printers", "/api/v1/version"].contains(url.path) { return url }
        guard PrinterChoice.valid(printerID),
              var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            throw MonitorError.invalidResponse
        }
        components.percentEncodedPath = "/p/" + printerID + components.percentEncodedPath
        guard let scoped = components.url else { throw MonitorError.invalidResponse }
        return scoped
    }

    func directory(_ endpoint: MonitorEndpoint) async throws -> [PrinterChoice] {
        struct Directory: Decodable { let printers: [PrinterChoice] }
        let data = try await fetch(endpoint.url(path: "/api/v1/printers"), mimeType: "application/json", sizeLimit: 65536)
        let choices = try JSONDecoder().decode(Directory.self, from: data).printers
        guard choices.first?.id == "main", choices.allSatisfy({ PrinterChoice.valid($0.id) }),
              Set(choices.map(\.id)).count == choices.count else { throw MonitorError.invalidResponse }
        return choices
    }

    @Published private(set) var response: MonitorResponse?
    @Published private var displayedFrame: DisplayedFrame?
    @Published private(set) var frameLoadingFailed = false
    @Published private(set) var connectionHint: String?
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

    func saveMaintenanceHours(_ hours: Double, asOf: String, source: String, expectedID: Int?,
                              endpoint: MonitorEndpoint) async throws {
        struct Submission: Encodable {
            let hours: Double
            let asOf: String
            let source: String
            let expectedId: Int?

            enum CodingKeys: CodingKey { case hours, asOf, source, expectedId }

            func encode(to encoder: Encoder) throws {
                var fields = encoder.container(keyedBy: CodingKeys.self)
                try fields.encode(hours, forKey: .hours)
                try fields.encode(asOf, forKey: .asOf)
                try fields.encode(source, forKey: .source)
                try fields.encode(expectedId, forKey: .expectedId)
            }
        }
        struct Receipt: Decodable { let baseline: MaintenanceHourBaseline }
        let data = try await post(Submission(hours: hours, asOf: asOf, source: source, expectedId: expectedID),
                                  url: endpoint.maintenanceHoursURL(), origin: endpoint.address)
        let stored = try JSONDecoder().decode(Receipt.self, from: data).baseline
        guard stored.id > 0, stored.hours == hours, stored.asOf == asOf, stored.source == source else {
            throw MonitorError.invalidResponse
        }
    }

    func saveMaintenanceRecord(_ fields: MaintenanceRecordFields, editing record: MaintenanceRecord?,
                               requestID: UUID, endpoint: MonitorEndpoint) async throws {
        guard fields != record?.fields else { return }
        struct NewRecord: Encodable { let requestId: String; let fields: MaintenanceRecordChanges }
        struct UpdateRecord: Encodable {
            let maintenanceId: Int
            let expectedRevision: Int
            let fields: MaintenanceRecordChanges
        }
        struct Receipt: Decodable { let maintenance_id: Int; let revision: Int? }
        let changes = MaintenanceRecordChanges(fields: fields, previous: record?.fields)
        let url = try endpoint.maintenanceRecordsURL(editing: record != nil)
        let data: Data
        if let record {
            data = try await post(UpdateRecord(maintenanceId: record.id, expectedRevision: record.revision,
                                               fields: changes), url: url, origin: endpoint.address)
        } else {
            data = try await post(NewRecord(requestId: requestID.uuidString.lowercased(), fields: changes),
                                  url: url, origin: endpoint.address)
        }
        let receipt = try JSONDecoder().decode(Receipt.self, from: data)
        guard receipt.maintenance_id > 0 else { throw MonitorError.invalidResponse }
        if let record, receipt.maintenance_id != record.id || (receipt.revision ?? -1) < record.revision {
            throw MonitorError.invalidResponse
        }
    }

    func reviewPhoto(_ id: String, endpoint: MonitorEndpoint) async throws -> UIImage {
        guard id.utf8.count == 37, id.range(of: "^vision-loose-[0-9a-f]{24}$", options: .regularExpression) != nil else {
            throw MonitorError.invalidResponse
        }
        let url = try endpoint.url(path: "/api/v1/vision/evidence/" + id + ".jpg")
        let data = try await fetch(url, mimeType: "image/jpeg", sizeLimit: 2 * 1024 * 1024)
        guard let image = UIImage(data: data) else { throw MonitorError.invalidResponse }
        return image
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

    struct FailurePage: Decodable {
        struct Item: Decodable { let saved: String; let photo: Data }
        let count: Int
        let items: [Item]
    }

    func failurePage(_ page: Int, endpoint: MonitorEndpoint) async throws -> FailurePage {
        let response = try await post(["page": page], url: endpoint.url(path: "/api/v1/vision/failure"),
                                      origin: endpoint.address, limit: 2_800_000)
        return try JSONDecoder().decode(FailurePage.self, from: response)
    }

    func saveFailure(_ photo: UIImage, endpoint: MonitorEndpoint) async throws -> String {
        struct Upload: Encodable { let photo: Data }
        struct Saved: Decodable { let count: Int; let added: Bool }
        let ratio = min(1, 1024 / max(photo.size.width, photo.size.height))
        let size = CGSize(width: photo.size.width * ratio, height: photo.size.height * ratio)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        format.opaque = true
        let data = UIGraphicsImageRenderer(size: size, format: format).jpegData(withCompressionQuality: 0.84) { _ in
            photo.draw(in: CGRect(origin: .zero, size: size))
        }
        guard data.count <= 524288 else { throw MonitorError.invalidResponse }
        let reply = try await post(Upload(photo: data), url: endpoint.url(path: "/api/v1/vision/failure"),
                                   origin: endpoint.address)
        let saved = try JSONDecoder().decode(Saved.self, from: reply)
        return (saved.added ? "등록했습니다" : "이미 등록된 사진입니다") + " · 총 \(saved.count)장"
    }

    private func post<T: Encodable>(_ body: T, url: URL, origin: String, using alternative: URLSession? = nil, limit: Int = 2048) async throws -> Data {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        var request = URLRequest(url: try scoped(url))
        request.httpMethod = "POST"
        request.setValue(origin, forHTTPHeaderField: "Origin")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.httpBody = try encoder.encode(body)
        let (data, result) = try await (alternative ?? session).data(for: request)
        guard let http = result as? HTTPURLResponse else { throw MonitorError.invalidResponse }
        guard http.statusCode == 200 else { throw MonitorError.httpStatus(http.statusCode) }
        guard http.mimeType == "application/json", data.count <= limit else { throw MonitorError.invalidResponse }
        return data
    }

    func run(address: String, active: Bool) async {
        let id = UUID()
        monitorID = id
        connectionHint = nil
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
                connectionHint = nil
                connection = .connected
                updateCamera(snapshot.print.camera, endpoint: endpoint, monitorID: id)
            } catch {
                guard !Task.isCancelled, monitorID == id else { return }
                connection = .unavailable
                switch error {
                case MonitorError.httpStatus(401), MonitorError.httpStatus(403):
                    connectionHint = "접근 권한을 확인하세요. Tailscale에서 서버 소유자 계정으로 연결하세요."
                case MonitorError.httpStatus(_), MonitorError.invalidResponse, is DecodingError:
                    connectionHint = "서버 응답을 읽지 못했습니다. 설정의 주소와 집 서버의 printowl 버전을 확인하세요."
                default:
                    connectionHint = "인터넷 연결과 iPhone의 Tailscale 연결을 켜고 집 서버가 온라인인지 확인하세요."
                }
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
        var request = URLRequest(url: try scoped(url))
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

struct SupplySnapshot: Decodable {
    struct Sample: Decodable {
        let received: Int
        let temp, rh: Double
        let rssi: Int?
    }
    struct Box: Decodable, Identifiable {
        let id, ceiling: Int
        let name, address, status: String
        let received, expected: String?
        let history: [Sample]
    }
    var boxes: [Box]?
    struct Spool: Decodable, Identifiable {
        let id: Int
        let box: Int?
        let label, channel, storage, opened, dried, verdict: String
        let remaining, rh: Double?
        let sampled, guide, url: String?
        let age, dryAge: Int?
    }
    struct Run: Decodable, Identifiable {
        let id, revision: Int
        let label, state, channel, receipt: String
        let assignment, basis: String?
        let grams: Double?
        let spool: Int?
        let editable: Bool
    }
    struct Rule: Decodable, Identifiable {
        let record, version, revision, every: Int
        let part, kind, unit, basis, status: String
        let due: Bool
        var id: Int { record }
    }
    let revision: Int
    let spools: [Spool]
    let runs: [Run]
    let rules: [Rule]
}

extension PrinterMonitor {
    func supplies(_ section: PrintowlSection, endpoint: MonitorEndpoint) async throws -> SupplySnapshot {
        let url = try endpoint.url(path: "/api/v1/supplies/" + section.rawValue)
        let data = try await fetch(url, mimeType: "application/json", sizeLimit: 1024 * 1024)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(SupplySnapshot.self, from: data)
    }

    func saveSupply<T: Encodable>(_ body: T, endpoint: MonitorEndpoint) async throws {
        let data = try await post(body, url: endpoint.url(path: "/api/v1/supplies"), origin: endpoint.address)
        guard try JSONDecoder().decode([String: Bool].self, from: data)["saved"] == true else {
            throw MonitorError.invalidResponse
        }
    }
}
